"""哔咔服务层：查详情/搜索 → 下载图片 → 生成 PDF。

与 jm/service.py 平行，不导入 AstrBot，日志器从外部注入，便于离线单测。
"""

from __future__ import annotations

import random
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..jm.models import AlbumHandle, AlbumInfo, PageRef, PreparedAlbum
from ..jm.pdf import build_pdfs, validate_pdf
from ..jm.utils import sanitize_filename
from .auth import PicaAuth
from .client import PicaAuthError, PicaClient, PicaError
from .utils import build_image_url, is_pica_id, pick_image_paths

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


@dataclass(slots=True)
class PicaSettings:
    """哔咔相关配置快照。"""

    account: str = ""
    password: str = ""
    proxy_url: str = ""
    timeout: int = 20
    retries: int = 3
    image_threads: int = 8
    max_pages: int = 0
    build_pdf: bool = True
    pdf_max_mb: int = 50
    keep_files: bool = False


@dataclass(slots=True)
class _PageTask:
    chapter_index: int
    chapter_title: str
    page_index: int
    original_name: str = ""
    urls: list[str] = field(default_factory=list)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _modify_md5(data: bytes) -> bytes:
    """在文件末尾追加一个随机字节改动 MD5，规避平台按原图哈希风控（解码器会忽略尾部）。"""
    return data + bytes([random.randrange(0, 128)])


def _image_suffix(original_name: str, url: str) -> str:
    for candidate in (original_name, urlsplit(url).path):
        suffix = Path(str(candidate or "")).suffix.lower()
        if suffix in _IMAGE_EXTS:
            return suffix
    return ".jpg"


def friendly_pica_error(exc: BaseException) -> str:
    """把哔咔侧异常翻译成用户能照着处理的一句话。"""
    if isinstance(exc, PicaError):
        return str(exc)
    text = " ".join(str(exc).split())
    lowered = text.lower()
    if isinstance(exc, TimeoutError) or "timed out" in lowered or "timeout" in lowered:
        return "连接哔咔服务器超时，请稍后重试或检查网络/代理。"
    if isinstance(exc, ConnectionError) or "connection" in lowered:
        return "无法连接哔咔服务器，请检查网络/代理后重试。"
    if len(text) > 160:
        text = text[:160] + "…"
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class PicaService:
    """一次请求生命周期内的哔咔服务对象。"""

    def __init__(
        self,
        *,
        settings: PicaSettings,
        work_root: Path,
        token_dir: Path,
        log: Any,
        client: Any | None = None,
    ) -> None:
        self.settings = settings
        self.work_root = Path(work_root)
        self.token_dir = Path(token_dir)
        self._log = log
        self.client = client or PicaClient(
            proxy_url=settings.proxy_url,
            timeout=settings.timeout,
            retries=settings.retries,
        )
        self.auth = PicaAuth(
            self.client,
            token_dir=self.token_dir,
            account=settings.account,
            password=settings.password,
        )

    # ------------------------------------------------------------------
    # 认证包装
    # ------------------------------------------------------------------

    def _with_auth(self, action):
        """带 token 执行；遇到认证失效时强制重登一次再重试。"""
        token = self.auth.get_token()
        try:
            return action(token)
        except PicaAuthError:
            token = self.auth.relogin()
            return action(token)

    def _download_with_auth(self, url: str) -> bytes:
        token = self.auth.get_token()
        try:
            return self.client.download_image(url, token)
        except PicaAuthError:
            token = self.auth.relogin()
            return self.client.download_image(url, token)

    # ------------------------------------------------------------------
    # 搜索 / 详情
    # ------------------------------------------------------------------

    def search(self, keyword: str, page: int = 1) -> dict:
        return self._with_auth(lambda token: self.client.search(keyword, page=page, token=token))

    def fetch_comic(self, comic_id: str) -> AlbumHandle:
        cid = str(comic_id or "").strip().lower()
        if not is_pica_id(cid):
            raise PicaError("哔咔作品 ID 应为 24 位十六进制字符，请核对后再试。")

        def load(token: str):
            comic = self.client.comic_info(cid, token)
            eps = self.client.episodes_all(cid, token)
            return comic, eps

        comic, eps = self._with_auth(load)
        if not isinstance(comic, dict) or not comic.get("_id"):
            raise PicaError("没有找到这个 ID 对应的哔咔作品，请核对 ID。")

        author_text = str(comic.get("author") or "").strip()
        authors = [
            part.strip()
            for part in author_text.replace("，", ",").replace("、", ",").split(",")
            if part.strip()
        ]
        episodes = [e for e in (eps or []) if isinstance(e, dict)]
        chapter_count = len(episodes) or _safe_int(comic.get("epsCount"), 0)
        info = AlbumInfo(
            requested_id=cid,
            album_id=str(comic.get("_id") or cid).lower(),
            name=str(comic.get("title") or f"哔咔{cid}"),
            authors=authors,
            page_count=_safe_int(comic.get("pagesCount"), 0),
            chapter_count=chapter_count,
            source="PICA",
        )
        return AlbumHandle(info=info, raw={"comic": comic, "eps": episodes})

    # ------------------------------------------------------------------
    # 下载与 PDF
    # ------------------------------------------------------------------

    def _collect_tasks(self, comic_id: str, episodes: list[dict]) -> tuple[list[_PageTask], int]:
        """拉取各章节的图片列表，整理成待下载任务；返回 (任务, 失败章节数)。"""
        ordered = sorted(
            [e for e in episodes if isinstance(e, dict)],
            key=lambda e: _safe_int(e.get("order"), 0),
        )
        tasks: list[_PageTask] = []
        failed_chapters = 0
        for episode in ordered:
            order = _safe_int(episode.get("order"), 0)
            title = str(episode.get("title") or "").strip()
            try:
                docs = self._with_auth(
                    lambda token, order=order: self.client.episode_pages_all(comic_id, order, token)
                )
            except PicaError as exc:
                failed_chapters += 1
                self._log.warning(
                    "[jmcomic] 哔咔%s 第 %s 章图片列表获取失败：%s", comic_id, order, exc
                )
                continue
            page_no = 0
            for doc in docs or []:
                media = (doc or {}).get("media") if isinstance(doc, dict) else None
                if not isinstance(media, dict):
                    continue
                paths = pick_image_paths(media)
                urls: list[str] = []
                for raw_path in paths:
                    try:
                        urls.append(build_image_url(str(media.get("fileServer") or ""), raw_path))
                    except ValueError:
                        continue
                if not urls:
                    continue
                page_no += 1
                tasks.append(
                    _PageTask(
                        chapter_index=order,
                        chapter_title=title,
                        page_index=page_no,
                        original_name=str(media.get("originalName") or ""),
                        urls=urls,
                    )
                )
        return tasks, failed_chapters

    def _download_pages(
        self, tasks: list[_PageTask], images_dir: Path
    ) -> tuple[list[PageRef], int]:
        """并发下载全部图片，返回 (按顺序的 PageRef, 失败图片数)。"""
        threads = max(1, min(_safe_int(self.settings.image_threads, 8), 32))
        images_dir.mkdir(parents=True, exist_ok=True)

        def fetch(index: int, task: _PageTask) -> Path | None:
            for url in task.urls:
                try:
                    data = self._download_with_auth(url)
                except PicaError as exc:
                    self._log.debug(
                        "[jmcomic] 哔咔图片候选地址失败（第 %s 张）：%s", index + 1, exc
                    )
                    continue
                except Exception as exc:
                    self._log.debug("[jmcomic] 哔咔图片下载异常（第 %s 张）：%s", index + 1, exc)
                    continue
                if not data:
                    continue
                suffix = _image_suffix(task.original_name, url)
                target = images_dir / f"{index + 1:04d}{suffix}"
                try:
                    target.write_bytes(_modify_md5(data))
                    return target
                except OSError as exc:
                    self._log.warning("[jmcomic] 哔咔图片写入失败（第 %s 张）：%s", index + 1, exc)
                    return None
            return None

        with ThreadPoolExecutor(max_workers=min(threads, max(1, len(tasks)))) as pool:
            results = list(pool.map(lambda pair: fetch(*pair), enumerate(tasks)))

        pages: list[PageRef] = []
        failed = 0
        for task, path in zip(tasks, results, strict=False):
            if path is None or not path.is_file():
                failed += 1
                continue
            pages.append(
                PageRef(
                    path=path,
                    chapter_index=task.chapter_index,
                    chapter_title=task.chapter_title,
                    page_index=task.page_index,
                )
            )
        return pages, failed

    def download(self, handle: AlbumHandle) -> PreparedAlbum:
        """下载整本作品并合成 PDF。"""
        info = handle.info
        comic_id = info.album_id
        raw = handle.raw if isinstance(handle.raw, dict) else {}
        episodes = [e for e in (raw.get("eps") or []) if isinstance(e, dict)]
        if not episodes:
            raise PicaError("该作品没有可用章节（可能已被下架或封禁）。")

        job_id = f"pica_{comic_id}_{uuid.uuid4().hex[:8]}"
        self.work_root.mkdir(parents=True, exist_ok=True)
        work_dir = self.work_root / job_id
        images_dir = work_dir / "images"
        pdf_dir = work_dir / "pdf"
        work_dir.mkdir(parents=True, exist_ok=True)

        try:
            tasks, failed_chapters = self._collect_tasks(comic_id, episodes)
            if not tasks:
                raise PicaError("没有获取到任何章节图片：所有章节都失败了，请检查网络/账号后重试。")
            max_pages = _safe_int(self.settings.max_pages, 0)
            if max_pages > 0 and len(tasks) > max_pages:
                raise PicaError(
                    f"页数 {len(tasks)} 超过插件上限 {max_pages}，已取消下载。"
                    "可在插件配置里调大「单本页数上限」。"
                )

            pages, failed_images = self._download_pages(tasks, images_dir)
            if not pages:
                raise PicaError("没有下载到任何图片：所有章节都失败了，请稍后重试。")

            info.page_count = len(pages)
            info.chapter_count = len(episodes)

            pdfs: list[Path] = []
            if self.settings.build_pdf:
                pdf_dir.mkdir(parents=True, exist_ok=True)
                stem = sanitize_filename(f"哔咔{info.album_id} {info.name}", 80)
                max_bytes = max(0, _safe_int(self.settings.pdf_max_mb, 50)) * 1024 * 1024
                pdfs = build_pdfs([p.path for p in pages], pdf_dir, stem, max_bytes=max_bytes)
                for pdf in pdfs:
                    validate_pdf(pdf)

            self._log.info(
                "[jmcomic] 哔咔%s 已下载 %s 页（失败 %s 页 / %s 章），生成 %s 个 PDF",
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
                shutil.rmtree(work_dir, ignore_errors=True)
            raise
