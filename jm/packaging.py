"""输出文件编排：PDF / 压缩包、加密、密码生成、文件名隐藏。

不导入 AstrBot；由 JmService 与 PicaService 共用，避免两边逻辑漂移。
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .archives import ArchiveError, build_archives, normalize_format, validate_archive
from .models import PageRef
from .passwords import PasswordError, generate_password
from .pdf import (
    PdfBuildError,
    build_pdfs_adaptive,
    clear_pdf_metadata,
    protect_pdf,
    validate_pdf,
)

_MB = 1024 * 1024

# PDF / 压缩包通过 OneBot 上传接口以 base64 内联发送的文件大小硬上限。
# NapCat 与 AstrBot 不在同一文件系统时本地路径不可见，base64 是跨容器的兜底；
# 超过该上限的文件无法送达。
FILE_INLINE_MAX_BYTES = 48 * _MB

# 单卷目标大小上限。比硬上限留出余量（同时覆盖 base64 膨胀后的请求体），
# 配置值超过它或填 0（不限制）一律按它处理，避免拆出的卷仍卡在边缘发不出去。
MAX_PART_BYTES = 40 * _MB


@dataclass(slots=True)
class OutputSettings:
    """输出与加密配置（JmSettings / PicaSettings 的公共基类）。"""

    timeout: int = 20
    build_pdf: bool = True
    pdf_max_mb: int = 40
    keep_files: bool = False
    build_archive: bool = False
    archive_format: str = "zip"
    archive_max_mb: int = 40
    encrypt_pdf: bool = False
    encrypt_archive: bool = False
    encrypt_names: bool = False
    password_source: str = "随机生成"
    fixed_password: str = ""
    random_length: int = 12
    random_digits: bool = True
    random_lowercase: bool = True
    random_uppercase: bool = True
    random_symbols: bool = True
    random_chinese: bool = False
    random_symbol_chars: str = "!@#$%^&*"
    chinese_source: str = "常用汉字"
    chinese_custom_chars: str = ""
    sentence_api_url: str = "https://v1.hitokoto.cn/?encode=text&charset=utf-8"
    sentence_max_length: int = 16
    sentence_keep_punctuation: bool = False
    date_password_format: str = "{date}{weekday}"


@dataclass(slots=True)
class OutputBundle:
    pdfs: list[Path] = field(default_factory=list)
    archives: list[Path] = field(default_factory=list)
    password: str = ""
    password_source: str = ""


class PackagingError(RuntimeError):
    """输出文件生成失败（可直接展示给用户）。"""


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def effective_part_bytes(mb: Any, default: int = 40) -> int:
    """把配置的单卷上限（MB）换算成字节，并钳制到单卷目标上限。

    ``0``（配置里表示不限制）与超过 :data:`MAX_PART_BYTES`（40 MB）的取值都按
    40 MB 处理：旧版本默认值 50 MB 也会按 40 MB 生效，避免拆出的卷太大或卡在
    base64 内联边缘发不出去。
    """
    raw = max(0, _safe_int(mb, default)) * _MB
    if raw <= 0 or raw > MAX_PART_BYTES:
        return MAX_PART_BYTES
    return raw


def _obfuscate_names(paths: list[Path]) -> list[Path]:
    """把输出文件改名为随机字符，隐藏作品名/号码；多卷时附加序号保持顺序。

    调用方保证这些文件位于插件自己的工作目录内。
    """
    total = len(paths)
    renamed: list[Path] = []
    for index, path in enumerate(paths):
        token = secrets.token_hex(8)
        suffix = path.suffix
        name = f"{token}_{index + 1}{suffix}" if total > 1 else f"{token}{suffix}"
        target = path.with_name(name)
        while target.exists():
            token = secrets.token_hex(8)
            name = f"{token}_{index + 1}{suffix}" if total > 1 else f"{token}{suffix}"
            target = path.with_name(name)
        path.replace(target)
        renamed.append(target)
    return renamed


def produce_outputs(
    pages: Sequence[PageRef],
    work_dir: Path,
    stem: str,
    settings: OutputSettings,
    log: Any = None,
    *,
    fetcher: Callable[[str, int], str] | None = None,
    now: datetime | None = None,
) -> OutputBundle:
    """按配置生成 PDF / 压缩包，必要时加密与隐藏名称。

    密码只在至少一种加密文件会被生成时生成；返回值里的 ``password``
    由调用方发送给用户，绝不可写入日志。
    """
    work_dir = Path(work_dir)
    image_paths = [p.path for p in pages]
    bundle = OutputBundle()
    if not image_paths:
        return bundle

    need_pdf = bool(settings.build_pdf)
    need_archive = bool(settings.build_archive)
    need_password = (need_pdf and settings.encrypt_pdf) or (
        need_archive and settings.encrypt_archive
    )
    password = ""
    if need_password:
        try:
            result = generate_password(settings, log=log, now=now, fetcher=fetcher)
        except PasswordError as exc:
            raise PackagingError(f"生成密码失败：{exc}") from exc
        password = result.password
        bundle.password = password
        bundle.password_source = result.source

    if need_pdf:
        pdf_dir = work_dir / "pdf"
        pdf_dir.mkdir(parents=True, exist_ok=True)
        try:
            pdfs = build_pdfs_adaptive(
                image_paths,
                pdf_dir,
                stem,
                max_bytes=effective_part_bytes(settings.pdf_max_mb, 40),
                log=log,
            )
        except PdfBuildError:
            raise
        except Exception as exc:
            raise PackagingError(f"生成 PDF 失败：{type(exc).__name__}: {exc}") from exc
        if settings.encrypt_pdf:
            for pdf in pdfs:
                protect_pdf(pdf, password, clear_metadata=bool(settings.encrypt_names))
        elif settings.encrypt_names:
            for pdf in pdfs:
                clear_pdf_metadata(pdf)
        for pdf in pdfs:
            validate_pdf(pdf)
        bundle.pdfs = pdfs

    if need_archive:
        archive_dir = work_dir / "archive"
        archive_dir.mkdir(parents=True, exist_ok=True)
        fmt = normalize_format(settings.archive_format)
        try:
            archives = build_archives(
                image_paths,
                archive_dir,
                stem,
                fmt=fmt,
                max_bytes=effective_part_bytes(settings.archive_max_mb, 40),
                password=password if settings.encrypt_archive else "",
                encrypt_names=bool(settings.encrypt_names and password and fmt == "7z"),
            )
        except ArchiveError:
            raise
        except Exception as exc:
            raise PackagingError(f"生成压缩包失败：{type(exc).__name__}: {exc}") from exc
        for archive in archives:
            validate_archive(archive, fmt)
        bundle.archives = archives

    if settings.encrypt_names:
        bundle.pdfs = _obfuscate_names(bundle.pdfs)
        bundle.archives = _obfuscate_names(bundle.archives)

    _warn_oversize(bundle.pdfs, "PDF", log)
    _warn_oversize(bundle.archives, "压缩包", log)
    return bundle


def _warn_oversize(paths: Sequence[Path], label: str, log: Any) -> None:
    """单卷仍超过内联上限（通常是单页就太大）时提前警告，便于排查发送失败。"""
    if log is None:
        return
    for path in paths:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > FILE_INLINE_MAX_BYTES:
            log.warning(
                "[jmcomic] %s 单卷 %.1f MB 仍超过发送上限 %s MB（单页过大，无法再拆）：%s",
                label,
                size / _MB,
                FILE_INLINE_MAX_BYTES // _MB,
                path.name,
            )
