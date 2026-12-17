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
from .pdf import PdfBuildError, build_pdfs, clear_pdf_metadata, protect_pdf, validate_pdf

_MB = 1024 * 1024


@dataclass(slots=True)
class OutputSettings:
    """输出与加密配置（JmSettings / PicaSettings 的公共基类）。"""

    timeout: int = 20
    build_pdf: bool = True
    pdf_max_mb: int = 50
    keep_files: bool = False
    build_archive: bool = False
    archive_format: str = "zip"
    archive_max_mb: int = 50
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


def _max_bytes(mb: Any, default: int) -> int:
    return max(0, _safe_int(mb, default)) * _MB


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
            pdfs = build_pdfs(
                image_paths,
                pdf_dir,
                stem,
                max_bytes=_max_bytes(settings.pdf_max_mb, 50),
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
                max_bytes=_max_bytes(settings.archive_max_mb, 50),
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

    return bundle
