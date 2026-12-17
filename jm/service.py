"""jmcomic 库的异步友好封装：查详情、下载图片、生成 PDF、网络自检。

这里不导入 AstrBot；日志器由 main 作为必传参数注入，离线单测可传替身。
jmcomic / img2pdf 均在函数内延迟导入，缺依赖时给出可读的报错而不是让插件加载失败。
"""

from __future__ import annotations

import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .models import AlbumHandle, AlbumInfo, PageRef, PreparedAlbum
from .pdf import PdfBuildError, build_pdfs, validate_pdf
from .utils import parse_cookies, sanitize_filename


class JmServiceError(RuntimeError):
    """可直接展示给用户的业务错误。"""


class JmDependencyError(JmServiceError):
    """缺少第三方依赖（jmcomic / img2pdf）。"""


@dataclass(slots=True)
class JmSettings:
    """插件配置快照。"""

    client_impl: str = "html"
    proxy_url: str = ""
    cookies: str = ""
    timeout: int = 20
    domain_list: list[str] = field(default_factory=list)
    image_threads: int = 8
    photo_threads: int = 2
    retry_times: int = 3
    send_images: bool = True
    send_pdf: bool = True
    build_pdf: bool = True
    pages_per_forward: int = 8
    forward_max_mb: int = 3
    send_interval: int = 1
    pdf_max_mb: int = 50
    max_pages: int = 0
    max_concurrent: int = 1
    allowed_sessions: list[str] = field(default_factory=list)
    keep_files: bool = False
    stale_hours: int = 24


def _proxy_dict(proxy_url: str) -> dict[str, str] | None:
    proxy = (proxy_url or "").strip()
    if not proxy:
        return None
    scheme = urlsplit(proxy).scheme.lower()
    if "socks" in scheme:
        # curl 系的 socks 代理需要带协议前缀，原样透传即可
        return {"http": proxy, "https": proxy}
    return {"http": proxy, "https": proxy}


def _clamp_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def build_option_dict(settings: JmSettings, base_dir: Path) -> dict[str, Any]:
    """把插件配置翻译成 jmcomic 的 option 字典（纯函数，便于单测）。"""
    impl = (settings.client_impl or "html").strip().lower()
    if impl not in ("api", "html"):
        impl = "html"

    threads = max(1, min(_clamp_int(settings.image_threads, 8), 32))
    photo_threads = max(1, min(_clamp_int(settings.photo_threads, 2), 16))
    retries = max(1, min(_clamp_int(settings.retry_times, 3), 10))
    timeout = max(5, min(_clamp_int(settings.timeout, 20), 120))
    domains = [str(d).strip() for d in (settings.domain_list or []) if str(d).strip()]
    domain_cfg: dict[str, list[str]] = {impl: domains} if domains else {}

    meta_data: dict[str, Any] = {
        "impersonate": "chrome",
        # None 表示交给 jmcomic 取系统环境变量里的代理；填了则显式使用
        "proxies": _proxy_dict(settings.proxy_url),
        "timeout": timeout,
    }
    cookies = parse_cookies(settings.cookies)
    if cookies:
        # 仅登录可见的作品需要；cookie 只交给请求层，不写日志
        meta_data["cookies"] = cookies

    return {
        "log": False,
        "dir_rule": {"rule": "Bd_Aid_Pindex_Pname", "base_dir": str(base_dir)},
        "download": {
            "cache": True,
            "image": {"decode": True, "suffix": None},
            "threading": {
                "image": threads,
                "photo": photo_threads,
            },
        },
        "client": {
            "impl": impl,
            "retry_times": retries,
            "domain": domain_cfg,
            "postman": {
                "type": "curl_cffi",
                "meta_data": meta_data,
            },
        },
        "plugins": {"valid": "ignore"},
    }


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def collect_pages(
    photo_items: Mapping[Any, Sequence[tuple[str, Any]]],
) -> list[PageRef]:
    """把 jmcomic 下载器的成功记录整理成按章节、页码排好序的 PageRef 列表。"""

    def photo_sort_key(pair: tuple[Any, Any]) -> int:
        return _safe_int(getattr(pair[0], "index", 0))

    pages: list[PageRef] = []
    ordered_photos = sorted(photo_items.items(), key=photo_sort_key)
    for position, (photo, items) in enumerate(ordered_photos, start=1):
        chapter_index = _safe_int(getattr(photo, "index", 0), position) or position
        chapter_title = str(getattr(photo, "name", "") or "").strip()
        ordered_items = sorted(
            items or [], key=lambda pair: _safe_int(getattr(pair[1], "index", 0))
        )
        page_no = 0
        for raw_path, _image in ordered_items:
            path = Path(str(raw_path))
            if not path.is_file():
                continue
            page_no += 1
            pages.append(
                PageRef(
                    path=path,
                    chapter_index=chapter_index,
                    chapter_title=chapter_title,
                    page_index=page_no,
                )
            )
    return pages


def friendly_error(exc: BaseException) -> str:
    """把 jmcomic 的英文/堆栈式异常翻译成用户能照着处理的一句话。"""
    name = type(exc).__name__
    text = str(exc)
    if "MissingAlbumPhoto" in name or "未匹配到" in text:
        return "没有找到这个号码对应的作品，请核对号码。"
    if "403" in text or "地区禁止" in text or "Restricted Access" in text:
        return (
            "访问被拒绝（403 / IP 地区受限）。请在插件配置里填写可用的代理，"
            "或换一个未被限制的代理节点。"
        )
    if "RequestRetryAllFail" in name or "请求重试全部失败" in text:
        return "所有 JM 入口都请求失败：当前网络直连不通。请配置代理后用 /jmnet 自检。"
    if "JsonResolveFail" in name or "ResponseUnexpected" in name:
        return "JM 返回了异常响应（可能被风控或域名失效）。可尝试换代理节点，或过一会儿再试。"
    if isinstance(exc, (JmDependencyError, JmServiceError, PdfBuildError)):
        return text
    short = " ".join(text.split())
    if len(short) > 160:
        short = short[:160] + "…"
    return f"{name}: {short}" if short else name


class JmService:
    """一次请求生命周期内的服务对象：查详情 → 下载 → 转 PDF。"""

    def __init__(self, *, settings: JmSettings, work_root: Path, log: Any) -> None:
        self.settings = settings
        self.work_root = Path(work_root)
        self._log = log

    # ------------------------------------------------------------------
    # 依赖加载
    # ------------------------------------------------------------------

    @staticmethod
    def _load_jmcomic():
        try:
            import jmcomic
            from jmcomic import JmOption
        except Exception as exc:  # ImportError 或依赖内部初始化失败
            raise JmDependencyError(
                "缺少依赖 jmcomic。请在 AstrBot 的插件依赖里安装 requirements.txt"
                "（jmcomic、img2pdf）。"
            ) from exc
        return jmcomic, JmOption

    def _new_option(self, base_dir: Path):
        _, option_cls = self._load_jmcomic()
        return option_cls.construct(build_option_dict(self.settings, base_dir))

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def fetch_album(self, album_id: str) -> AlbumHandle:
        """查询作品详情；返回可展示的 info 和后续下载要用的原始实体。"""
        option = self._new_option(self.work_root)
        client = option.new_jm_client()
        try:
            album = client.get_album_detail(album_id)
        except Exception as exc:
            raise JmServiceError(friendly_error(exc)) from exc

        info = AlbumInfo(
            requested_id=str(album_id),
            album_id=str(getattr(album, "album_id", album_id)),
            name=str(getattr(album, "name", "") or f"JM{album_id}"),
            authors=[str(a) for a in (getattr(album, "authors", None) or [])],
            page_count=_safe_int(getattr(album, "page_count", 0)),
            chapter_count=len(getattr(album, "episode_list", None) or []) or 1,
        )
        return AlbumHandle(info=info, raw=album)

    # ------------------------------------------------------------------
    # 下载与 PDF
    # ------------------------------------------------------------------

    def download(self, handle: AlbumHandle) -> PreparedAlbum:
        """下载整本作品（跳过已有图片），合成 PDF，返回产物描述。"""
        jmcomic, _ = self._load_jmcomic()
        info = handle.info
        album = handle.raw

        job_id = f"{info.album_id}_{uuid.uuid4().hex[:8]}"
        self.work_root.mkdir(parents=True, exist_ok=True)
        work_dir = self.work_root / job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        pdf_dir = work_dir / "pdf"

        try:
            option = self._new_option(work_dir)
            with jmcomic.new_downloader(option) as downloader:
                downloader.download_by_album_detail(album)

            success_dict = downloader.download_success_dict.get(album, {})
            failed_images = len(downloader.download_failed_image)
            failed_chapters = len(downloader.download_failed_photo)

            pages = collect_pages(success_dict)
            if not pages:
                raise JmServiceError(
                    "没有下载到任何图片：所有章节可能都失败了，请用 /jmnet 检查网络或稍后重试。"
                )

            pdfs: list[Path] = []
            if self.settings.build_pdf:
                pdf_dir.mkdir(parents=True, exist_ok=True)
                stem = sanitize_filename(f"JM{info.album_id} {info.name}", 80)
                max_bytes = max(0, _safe_int(self.settings.pdf_max_mb, 50)) * 1024 * 1024
                pdfs = build_pdfs(
                    [p.path for p in pages],
                    pdf_dir,
                    stem,
                    max_bytes=max_bytes,
                )
                for pdf in pdfs:
                    validate_pdf(pdf)

            self._log.info(
                "[jmcomic] JM%s 已下载 %s 页（失败 %s 页 / %s 章），生成 %s 个 PDF",
                info.album_id,
                len(pages),
                failed_images,
                failed_chapters,
                len(pdfs),
            )
            return PreparedAlbum(
                info=info,
                pages=pages,
                pdfs=pdfs,
                failed_images=failed_images,
                failed_chapters=failed_chapters,
                work_dir=work_dir,
            )
        except Exception:
            if not self.settings.keep_files:
                shutil.rmtree(str(work_dir), ignore_errors=True)
            raise

    # ------------------------------------------------------------------
    # 网络自检
    # ------------------------------------------------------------------

    def probe_network(self) -> list[tuple[str, str, bool, str]]:
        """并发探测几个关键入口，返回 [(类别, 主机, 是否可用, 说明)]。"""
        try:
            from jmcomic import JmModuleConfig as cfg
        except Exception as exc:
            raise JmDependencyError(
                "缺少依赖 jmcomic，无法进行网络自检。先安装 requirements.txt。"
            ) from exc

        targets: list[tuple[str, str]] = [
            ("发布页", str(cfg.JM_PUB_URL)),
            ("跳转页", str(cfg.JM_REDIRECT_URL)),
        ]
        cached_html = getattr(cfg, "DOMAIN_HTML_LIST", None) or getattr(cfg, "DOMAIN_HTML", None)
        if isinstance(cached_html, str):
            cached_html = [cached_html]
        for host in list(cached_html or [])[:2]:
            host = str(host)
            url = host if host.startswith("http") else f"https://{host}"
            targets.append(("网页", url))
        for host in list(getattr(cfg, "DOMAIN_API_LIST", []) or [])[:3]:
            targets.append(("接口", f"https://{host}"))

        unique: list[tuple[str, str]] = []
        seen: set[str] = set()
        for label, url in targets:
            if url not in seen:
                seen.add(url)
                unique.append((label, url))

        proxy = _proxy_dict(self.settings.proxy_url)

        def check(item: tuple[str, str]) -> tuple[str, str, bool, str]:
            label, url = item
            host = urlsplit(url).hostname or url
            try:
                from curl_cffi import requests as curl_requests

                kwargs: dict[str, Any] = {
                    "impersonate": "chrome",
                    "timeout": 8,
                    "allow_redirects": True,
                }
                if proxy:
                    kwargs["proxies"] = proxy
                resp = curl_requests.get(url, **kwargs)
                code = int(resp.status_code)
                if 200 <= code < 400:
                    return label, host, True, f"HTTP {code}"
                if code in (403, 429):
                    return label, host, False, f"HTTP {code}（被拒绝/地区受限）"
                return label, host, False, f"HTTP {code}"
            except Exception as exc:
                detail = " ".join(str(exc).split())[:70]
                return label, host, False, f"{type(exc).__name__}: {detail}"

        with ThreadPoolExecutor(max_workers=min(6, len(unique))) as pool:
            return list(pool.map(check, unique))


def cleanup_stale_work_dirs(work_root: Path, max_age_hours: float, log: Any = None) -> int:
    """删除 ``work_root`` 下超过 ``max_age_hours`` 的遗留任务目录。

    用于清理进程被强杀、断电等情况下没来得及删除的工作目录。``max_age_hours <= 0``
    表示不清理。返回删除的目录数量。
    """
    try:
        age = float(max_age_hours)
    except (TypeError, ValueError):
        return 0
    if age <= 0:
        return 0
    root = Path(work_root)
    if not root.is_dir():
        return 0
    try:
        cutoff = time.time() - age * 3600
        children = list(root.iterdir())
    except OSError:
        return 0

    removed = 0
    for child in children:
        try:
            if not child.is_dir() or child.stat().st_mtime >= cutoff:
                continue
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
        except OSError:
            continue
    if removed and log is not None:
        log.info("[jmcomic] 已清理 %s 个超过 %s 小时的遗留任务目录", removed, age)
    return removed
