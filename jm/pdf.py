"""PDF 生成：优先用 img2pdf 直接封装图片，必要时回退到 Pillow 重编码。

不导入 AstrBot；``img2pdf`` 与 ``Pillow`` 都在函数内部延迟导入，方便离线测试替换。
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

Renderer = Callable[[Sequence[Path], Path], None]
JpegRenderer = Callable[[Sequence[Path], Path, int], None]

# 自动压缩时依次尝试的 JPEG 质量（从高到低）。只在单卷无损体积超过上限时才启用，
# 二分查找「能装进上限的最高质量」，实现尽量小的画质损失；连最低档也装不下时
# 才退回按页拆卷（保住无损质量）。
JPEG_QUALITY_LADDER = (95, 92, 90, 87, 85, 82, 80, 78, 76, 75)


class PdfBuildError(RuntimeError):
    """图片无法合成 PDF。"""


# 比它小的一定不是正常漫画 PDF，视为生成失败而不是发给用户
MIN_PDF_BYTES = 1024


def validate_pdf(path: Path) -> None:
    """确认生成物是有效 PDF：文件存在、不小于 1KB、以 ``%PDF-`` 开头。"""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise PdfBuildError(f"PDF 文件不存在：{path.name}") from exc
    if size < MIN_PDF_BYTES:
        raise PdfBuildError(f"生成的 PDF 为空或过小（{size} 字节）：{path.name}")
    try:
        with path.open("rb") as fp:
            head = fp.read(5)
    except OSError as exc:
        raise PdfBuildError(f"PDF 文件无法读取：{path.name}") from exc
    if head != b"%PDF-":
        raise PdfBuildError(f"生成的文件不是有效 PDF（缺少 %PDF- 文件头）：{path.name}")


def clear_pdf_metadata(path: Path) -> None:
    """清空 PDF 元数据（标题/作者等），用于隐藏输出文件信息。"""
    try:
        from pypdf import PdfReader, PdfWriter
    except Exception as exc:
        raise PdfBuildError(
            "缺少依赖 pypdf，无法清理 PDF 元数据。请安装 requirements.txt 中的依赖"
            "（pypdf、cryptography）。"
        ) from exc
    tmp = path.with_name(f".{path.name}.meta")
    try:
        reader = PdfReader(str(path))
        if not reader.metadata:
            return
        writer = PdfWriter(clone_from=reader)
        writer.metadata = None
        with tmp.open("wb") as fp:
            writer.write(fp)
        tmp.replace(path)
    except PdfBuildError:
        raise
    except Exception as exc:
        raise PdfBuildError(f"清理 PDF 元数据失败：{type(exc).__name__}") from exc
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def protect_pdf(path: Path, password: str, *, clear_metadata: bool = False) -> None:
    """给 PDF 加上 AES-256 打开密码（就地覆盖）。

    密码按 UTF-8 处理，pypdf 的 AES-256 支持中文、空格等字符；但较旧的 PDF 阅读器
    对非 ASCII 密码兼容性差，遇到打不开时建议改用 ASCII 密码或改用压缩包。
    异常信息不包含密码原文。
    """
    if not password:
        raise PdfBuildError("加密密码为空")
    try:
        from pypdf import PdfReader, PdfWriter
    except Exception as exc:
        raise PdfBuildError(
            "缺少依赖 pypdf，无法加密 PDF。请安装 requirements.txt 中的依赖"
            "（pypdf、cryptography）。"
        ) from exc

    tmp = path.with_name(f".{path.name}.enc")
    try:
        reader = PdfReader(str(path))
        writer = PdfWriter(clone_from=reader)
        if clear_metadata:
            writer.metadata = None
        writer.encrypt(user_password=password, owner_password=password, algorithm="AES-256")
        with tmp.open("wb") as fp:
            writer.write(fp)
        tmp.replace(path)
    except Exception as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        if isinstance(exc, PdfBuildError):
            raise
        raise PdfBuildError(f"PDF 加密失败：{type(exc).__name__}") from exc


def _encode_jpeg_pages(image_paths: Sequence[Path], tmp_dir: str | Path, quality: int) -> list[str]:
    """把图片逐张重编码为 RGB JPEG（跳过打不开的坏图），返回新文件路径列表。"""
    from PIL import Image

    converted: list[str] = []
    for index, raw_path in enumerate(image_paths):
        try:
            with Image.open(raw_path) as im:
                has_alpha = im.mode in ("RGBA", "LA") or (
                    im.mode == "P" and "transparency" in im.info
                )
                if has_alpha:
                    rgba = im.convert("RGBA")
                    canvas = Image.new("RGB", rgba.size, (255, 255, 255))
                    canvas.paste(rgba, mask=rgba.split()[-1])
                    target = canvas
                else:
                    target = im.convert("RGB")
                dst = Path(tmp_dir) / f"{index:05d}.jpg"
                target.save(dst, "JPEG", quality=quality)
                converted.append(str(dst))
        except Exception:  # noqa: S112 - 跳过坏图，无可用图时由调用方统一报错
            continue
    return converted


def render_pdf(image_paths: Sequence[Path], out_path: Path) -> None:
    """把一组图片按顺序写成一个 PDF 文件。

    先走 img2pdf 原始流直封（无损、最快）；失败时用 Pillow 把每张图重编码为
    RGB JPEG 再封，跳过确实打不开的坏图。
    """
    import img2pdf

    paths = [str(p) for p in image_paths]
    try:
        with open(out_path, "wb") as fp:
            img2pdf.convert(paths, outputstream=fp)
        return
    except Exception as first_error:
        fallback_error = first_error

    with tempfile.TemporaryDirectory(prefix="jm_pdf_") as tmp:
        converted = _encode_jpeg_pages(image_paths, tmp, 90)
        if not converted:
            raise PdfBuildError(f"图片无法转换为 PDF：{fallback_error}") from fallback_error

        try:
            with open(out_path, "wb") as fp:
                img2pdf.convert(converted, outputstream=fp)
        except Exception as exc:
            raise PdfBuildError(f"图片无法转换为 PDF：{exc}") from exc


def render_pdf_jpeg(image_paths: Sequence[Path], out_path: Path, quality: int) -> None:
    """按指定 JPEG 质量重编码后封装 PDF（体积超限时自动压缩用）。"""
    import img2pdf

    quality = max(1, min(int(quality), 100))
    with tempfile.TemporaryDirectory(prefix="jm_pdf_jpg_") as tmp:
        converted = _encode_jpeg_pages(image_paths, tmp, quality)
        if not converted:
            raise PdfBuildError("图片无法转换为 PDF（JPEG 压缩）：没有可用图片")
        try:
            with open(out_path, "wb") as fp:
                img2pdf.convert(converted, outputstream=fp)
        except Exception as exc:
            raise PdfBuildError(f"图片无法转换为 PDF（JPEG 压缩）：{exc}") from exc


def _render_range(
    paths: Sequence[Path],
    start: int,
    end: int,
    out_dir: Path,
    stem: str,
    max_bytes: int,
    renderer: Renderer,
) -> list[Path]:
    """渲染 [start, end) 区间的图片；若超出 max_bytes 且不止一页，对半拆开重来。"""
    out_path = out_dir / f"{stem}_{start + 1:03d}-{end:03d}.pdf"
    renderer(paths[start:end], out_path)
    size = out_path.stat().st_size
    if max_bytes > 0 and size > max_bytes and end - start > 1:
        out_path.unlink(missing_ok=True)
        middle = start + (end - start) // 2
        left = _render_range(paths, start, middle, out_dir, stem, max_bytes, renderer)
        right = _render_range(paths, middle, end, out_dir, stem, max_bytes, renderer)
        return left + right
    return [out_path]


def build_pdfs(
    image_paths: Sequence[Path],
    out_dir: Path,
    stem: str,
    max_bytes: int = 0,
    renderer: Renderer | None = None,
) -> list[Path]:
    """生成一个或多个 PDF。

    * 未超过 ``max_bytes``（或 ``max_bytes <= 0``）：返回单卷 ``<stem>.pdf``；
    * 超过上限：按页对半拆卷，返回 ``<stem>_001-050.pdf`` 这类多卷文件。

    每卷只会在确实超出上限时才会继续二分，极端情况（单页就超大）至少返回该单页成卷。
    """
    if not image_paths:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    render = renderer or render_pdf

    parts = _render_range(image_paths, 0, len(image_paths), out_dir, stem, max_bytes, render)
    if len(parts) == 1:
        final = out_dir / f"{stem}.pdf"
        if parts[0] != final:
            if final.exists():
                final.unlink()
            parts[0].replace(final)
        return [final]
    return parts


def _log_info(log: Any, message: str, *args: Any) -> None:
    if log is None:
        return
    try:
        log.info(message, *args)
    except Exception:
        pass


def _log_warning(log: Any, message: str, *args: Any) -> None:
    if log is None:
        return
    try:
        log.warning(message, *args)
    except Exception:
        pass


def _try_fit_quality(
    paths: Sequence[Path],
    target: Path,
    max_bytes: int,
    jpeg_renderer: JpegRenderer,
    ladder: Sequence[int],
) -> tuple[int | None, int, int | None]:
    """找到能让整段 PDF 不超过 ``max_bytes`` 的最高 JPEG 质量。

    质量表从高到低排列，质量越低体积越小，满足单调性。先试最高质量（多数情况
    降一点点就够），再试最低质量判断是否还有必要二分；所有尝试都写到临时文件，
    不改动调用方已有的无损 PDF。

    返回 (选中的质量或 None, 渲染次数, 临时文件当前对应的质量)。
    """
    if not ladder:
        return None, 0, None
    attempts = 0
    last_quality: int | None = None

    def attempt(quality: int) -> bool:
        nonlocal attempts, last_quality
        jpeg_renderer(paths, target, quality)
        attempts += 1
        last_quality = quality
        try:
            return target.stat().st_size <= max_bytes
        except OSError:
            return False

    top = int(ladder[0])
    if attempt(top):
        return top, attempts, last_quality
    if len(ladder) == 1:
        return None, attempts, last_quality
    lowest = int(ladder[-1])
    if not attempt(lowest):
        return None, attempts, last_quality

    best = lowest
    lo, hi = 1, len(ladder) - 2
    while lo <= hi:
        mid = (lo + hi) // 2
        quality = int(ladder[mid])
        if attempt(quality):
            best = quality
            hi = mid - 1  # 还能更高清？继续往高质量方向找
        else:
            lo = mid + 1
    return best, attempts, last_quality


def _adaptive_range(
    paths: Sequence[Path],
    start: int,
    end: int,
    out_dir: Path,
    stem: str,
    max_bytes: int,
    renderer: Renderer,
    jpeg_renderer: JpegRenderer,
    ladder: Sequence[int],
    log: Any,
) -> list[Path]:
    """渲染 [start, end) 区间：无损 → 超限时自动降压缩 → 仍不行才按页对半拆。"""
    out_path = out_dir / f"{stem}_{start + 1:03d}-{end:03d}.pdf"
    renderer(paths[start:end], out_path)
    size = out_path.stat().st_size
    if max_bytes <= 0 or size <= max_bytes:
        return [out_path]

    # 先把整段尝试压到上限以内：先试最高质量，再二分找能装下的最高质量。
    attempts = 0
    best: int | None = None
    try_path = out_path.with_name(f".{out_path.name}.try")
    try:
        try:
            best, attempts, last_quality = _try_fit_quality(
                paths[start:end], try_path, max_bytes, jpeg_renderer, ladder
            )
        except Exception as exc:
            _log_warning(log, "[jmcomic] PDF 自动压缩失败，改为按页拆卷：%s", exc)
            best, last_quality = None, None
        if best is not None:
            # 临时文件当前未必是 best 档位（例如最低档测试后二分未重渲），需要时补渲一次。
            if last_quality != best:
                jpeg_renderer(paths[start:end], try_path, best)
                attempts += 1
            final_size = try_path.stat().st_size
            try_path.replace(out_path)
            _log_info(
                log,
                "[jmcomic] PDF %.1f MB 超过单卷上限 %.1f MB，已自动压缩为 JPEG 质量 %s"
                "（%.1f MB，尝试 %s 次）",
                size / (1024 * 1024),
                max_bytes / (1024 * 1024),
                best,
                final_size / (1024 * 1024),
                attempts,
            )
            return [out_path]
    finally:
        try_path.unlink(missing_ok=True)

    # 连最低质量也装不下（或图片无法重编码）：多页就对半拆，单页只能无损保留。
    if end - start > 1:
        out_path.unlink(missing_ok=True)
        middle = start + (end - start) // 2
        left = _adaptive_range(
            paths,
            start,
            middle,
            out_dir,
            stem,
            max_bytes,
            renderer,
            jpeg_renderer,
            ladder,
            log,
        )
        right = _adaptive_range(
            paths,
            middle,
            end,
            out_dir,
            stem,
            max_bytes,
            renderer,
            jpeg_renderer,
            ladder,
            log,
        )
        return left + right
    return [out_path]


def build_pdfs_adaptive(
    image_paths: Sequence[Path],
    out_dir: Path,
    stem: str,
    max_bytes: int = 0,
    *,
    renderer: Renderer | None = None,
    jpeg_renderer: JpegRenderer | None = None,
    quality_ladder: Sequence[int] = JPEG_QUALITY_LADDER,
    log: Any = None,
) -> list[Path]:
    """生成 PDF，超限时先自动轻微压缩，装不下再按页拆卷。

    1. 无损封装；不超过 ``max_bytes`` 直接使用；
    2. 超出上限：在 ``quality_ladder`` 中二分找「能装下的最高 JPEG 质量」，
       只降刚好够用的那一点画质；
    3. 最低质量仍装不下：按页对半拆卷，每个半卷重复 1–2 步（无损优先）。

    最终至少返回一个 PDF（单页且无论如何都超限时保留无损原件）。
    """
    if not image_paths:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    render = renderer or render_pdf
    render_jpeg = jpeg_renderer or render_pdf_jpeg

    parts = _adaptive_range(
        image_paths,
        0,
        len(image_paths),
        out_dir,
        stem,
        max_bytes,
        render,
        render_jpeg,
        quality_ladder,
        log,
    )
    if len(parts) == 1:
        final = out_dir / f"{stem}.pdf"
        if parts[0] != final:
            if final.exists():
                final.unlink()
            parts[0].replace(final)
        return [final]
    return parts
