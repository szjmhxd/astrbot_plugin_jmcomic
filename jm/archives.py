"""压缩包生成与校验：ZIP（AES-256 可选）与 7z（可加密内部文件名）。

不导入 AstrBot；依赖在函数内延迟导入，缺失时给出可读报错。
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path

ArchiveRenderer = Callable[[Sequence[Path], Path], None]

MIN_ARCHIVE_BYTES = 22
_ZIP_MAGIC = b"PK\x03\x04"
_7Z_MAGIC = b"7z\xbc\xaf'\x1c"


class ArchiveError(RuntimeError):
    """压缩包无法生成或校验失败。"""


def normalize_format(fmt: str) -> str:
    value = str(fmt or "zip").strip().lower().lstrip(".")
    if value in ("7z", "7zip"):
        return "7z"
    return "zip"


def _entry_name(index: int, path: Path) -> str:
    suffix = path.suffix.lower() or ".jpg"
    return f"{index:04d}{suffix}"


def _write_zip(image_paths: Sequence[Path], out_path: Path, password: str = "") -> None:
    if password:
        try:
            import pyzipper
        except Exception as exc:
            raise ArchiveError(
                "缺少依赖 pyzipper，无法生成加密 ZIP。请安装 requirements.txt 中的依赖。"
            ) from exc
        with pyzipper.AESZipFile(
            out_path,
            "w",
            compression=pyzipper.ZIP_STORED,
            encryption=pyzipper.WZ_AES,
        ) as archive:
            archive.setpassword(password.encode("utf-8"))
            archive.setencryption(pyzipper.WZ_AES, nbits=256)
            for index, path in enumerate(image_paths, start=1):
                archive.write(path, arcname=_entry_name(index, path))
        return

    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_STORED) as archive:
        for index, path in enumerate(image_paths, start=1):
            archive.write(path, arcname=_entry_name(index, path))


def _write_7z(
    image_paths: Sequence[Path],
    out_path: Path,
    password: str = "",
    encrypt_names: bool = False,
) -> None:
    try:
        import py7zr
    except Exception as exc:
        raise ArchiveError(
            "缺少依赖 py7zr，无法生成 7z 压缩包。请安装 requirements.txt 中的依赖。"
        ) from exc
    options: dict[str, object] = {
        "password": password or None,
        "header_encryption": bool(password and encrypt_names),
    }
    copy_filter = getattr(py7zr, "FILTER_COPY", None)
    if copy_filter is not None:
        options["filters"] = [{"id": copy_filter}]
    with py7zr.SevenZipFile(out_path, "w", **options) as archive:
        for index, path in enumerate(image_paths, start=1):
            archive.write(path, arcname=_entry_name(index, path))


def write_archive(
    image_paths: Sequence[Path],
    out_path: Path,
    fmt: str = "zip",
    password: str = "",
    encrypt_names: bool = False,
) -> None:
    """把一个图片序列写入压缩包。

    - ZIP：无密码可用标准库；有密码用 pyzipper 的 AES-256。ZIP 格式本身不支持
      加密内部文件名（条目名只是 0001.jpg 这样的序号）。
    - 7z：有密码时加密内容；``encrypt_names=True`` 时同时开启头部加密隐藏内部文件名。
    """
    if not image_paths:
        raise ArchiveError("没有可打包的图片")
    kind = normalize_format(fmt)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if kind == "7z":
            _write_7z(image_paths, out_path, password=password, encrypt_names=encrypt_names)
        else:
            _write_zip(image_paths, out_path, password=password)
    except ArchiveError:
        raise
    except Exception as exc:
        raise ArchiveError(f"生成压缩包失败：{type(exc).__name__}: {exc}") from exc


def validate_archive(path: Path, fmt: str = "zip") -> None:
    """确认文件存在、非空且文件头符合对应压缩包格式。"""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ArchiveError(f"压缩包不存在：{path.name}") from exc
    if size < MIN_ARCHIVE_BYTES:
        raise ArchiveError(f"生成的压缩包为空或过小（{size} 字节）：{path.name}")
    try:
        with path.open("rb") as fp:
            head = fp.read(6)
    except OSError as exc:
        raise ArchiveError(f"压缩包无法读取：{path.name}") from exc
    kind = normalize_format(fmt)
    expected = _7Z_MAGIC if kind == "7z" else _ZIP_MAGIC
    if not head.startswith(expected):
        raise ArchiveError(f"生成的文件不是有效 {kind} 压缩包：{path.name}")


def _render_range(
    paths: Sequence[Path],
    start: int,
    end: int,
    out_dir: Path,
    stem: str,
    ext: str,
    max_bytes: int,
    renderer: ArchiveRenderer,
) -> list[Path]:
    out_path = out_dir / f"{stem}_{start + 1:03d}-{end:03d}.{ext}"
    renderer(paths[start:end], out_path)
    size = out_path.stat().st_size
    if max_bytes > 0 and size > max_bytes and end - start > 1:
        out_path.unlink(missing_ok=True)
        middle = start + (end - start) // 2
        left = _render_range(paths, start, middle, out_dir, stem, ext, max_bytes, renderer)
        right = _render_range(paths, middle, end, out_dir, stem, ext, max_bytes, renderer)
        return left + right
    return [out_path]


def build_archives(
    image_paths: Sequence[Path],
    out_dir: Path,
    stem: str,
    fmt: str = "zip",
    max_bytes: int = 0,
    password: str = "",
    encrypt_names: bool = False,
    renderer: ArchiveRenderer | None = None,
) -> list[Path]:
    """生成一个或多个压缩包；超过 ``max_bytes`` 时按页对半拆分。"""
    if not image_paths:
        return []
    kind = normalize_format(fmt)
    out_dir.mkdir(parents=True, exist_ok=True)
    render = renderer or (
        lambda paths, out: write_archive(
            paths,
            out,
            fmt=kind,
            password=password,
            encrypt_names=encrypt_names,
        )
    )

    parts = _render_range(image_paths, 0, len(image_paths), out_dir, stem, kind, max_bytes, render)
    if len(parts) == 1:
        final = out_dir / f"{stem}.{kind}"
        if parts[0] != final:
            if final.exists():
                final.unlink()
            parts[0].replace(final)
        return [final]
    return parts
