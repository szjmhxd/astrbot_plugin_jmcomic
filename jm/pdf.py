"""PDF 生成：优先用 img2pdf 直接封装图片，必要时回退到 Pillow 重编码。

不导入 AstrBot；``img2pdf`` 与 ``Pillow`` 都在函数内部延迟导入，方便离线测试替换。
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

Renderer = Callable[[Sequence[Path], Path], None]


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

    from PIL import Image

    with tempfile.TemporaryDirectory(prefix="jm_pdf_") as tmp:
        converted: list[str] = []
        for index, raw_path in enumerate(paths):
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
                    dst = Path(tmp) / f"{index:05d}.jpg"
                    target.save(dst, "JPEG", quality=90)
                    converted.append(str(dst))
            except Exception:  # noqa: S112 - 跳过打不开的坏图，后续无图时会统一报错
                continue

        if not converted:
            raise PdfBuildError(f"图片无法转换为 PDF：{fallback_error}") from fallback_error

        try:
            with open(out_path, "wb") as fp:
                img2pdf.convert(converted, outputstream=fp)
        except Exception as exc:
            raise PdfBuildError(f"图片无法转换为 PDF：{exc}") from exc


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
