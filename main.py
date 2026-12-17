"""JM / 哔咔漫画下载插件（AstrBot）。

把开源的 jmcomic 库（JM）与哔咔（Picacomic）接口包成一个 QQ 机器人插件：

1. 用户发送号码（``/jm 422866``，或私聊里直接发数字）；
2. 插件先查回名称/作者/页数并回复；
3. 按插件配置发送图片（合并转发或逐张）、密码（仅加密时）、PDF / 压缩包。

哔咔侧额外支持 ``/pica <关键词>`` 搜索，再 ``/pica <24位ID>`` 下载整本。

实现约束（与 AstrBot 插件规范对齐）：
* 日志只从 ``astrbot.api.logger`` 导入，不碰标准库 logging；
* 网络与下载等阻塞调用全部丢进 ``asyncio.to_thread``，不卡事件循环；
* 运行数据写在插件数据目录 ``data/plugin_data/<插件名>/`` 下，默认发完即删；
* 所有 Handler 都定义在 ``Star`` 子类中，由 AstrBot 自动发现，不使用已弃用的
  ``@register`` 装饰器。
"""

from __future__ import annotations

import asyncio
import base64
import shutil
import time
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import File, Image, Node, Nodes, Plain
from astrbot.api.star import Context, Star, StarTools

from .jm.models import AlbumInfo, PreparedAlbum
from .jm.packaging import FILE_INLINE_MAX_BYTES
from .jm.password_image import render_password_image
from .jm.service import JmService, JmSettings, cleanup_stale_work_dirs, friendly_error
from .jm.utils import format_album_summary, parse_album_id, plan_forward_cards, shorten
from .pica.service import PicaService, PicaSettings, friendly_pica_error
from .pica.utils import (
    format_pica_search,
    format_pica_summary,
    is_pica_id,
    parse_pica_target,
)

PLUGIN_NAME = "astrbot_plugin_jmcomic"
# 与 metadata.yaml 的 version 保持一致（语义化版本，不带 v 前缀）。
PLUGIN_VERSION = "2.0.0"

# 合并转发节点里的发送者昵称；JM 用固定昵称，哔咔按来源显示。
FORWARD_NICKNAME = "JM"
FORWARD_NICKNAME_PICA = "哔咔"


class JmComicPlugin(Star):
    """JM 漫画下载：发号码 → 回名称 → 合并转发图片 + 单独发 PDF。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        super().__init__(context)
        self.config: Any = config if config is not None else {}
        self._busy: set[str] = set()
        self._download_sem: asyncio.Semaphore | None = None
        self._download_sem_limit = 0
        logger.info("[jmcomic] 插件已加载，版本 v%s", PLUGIN_VERSION)

    # ------------------------------------------------------------------
    # 配置读取
    # ------------------------------------------------------------------

    def _opt(self, group: str, key: str, default: Any) -> Any:
        """安全读取分组配置；配置缺失或形态异常时一律回落到默认值。"""
        try:
            section = self.config.get(group) or {}
            value = section.get(key, default)
            return default if value is None else value
        except Exception:
            return default

    def _output_kwargs(self, send_pdf: bool, send_archive: bool) -> dict[str, Any]:
        """输出文件与加密相关的配置项（JmSettings / PicaSettings 共用）。"""

        def as_int(value: Any, default: int, low: int, high: int) -> int:
            try:
                return max(low, min(int(value), high))
            except (TypeError, ValueError):
                return default

        return {
            "build_pdf": send_pdf,
            "pdf_max_mb": as_int(self._opt("delivery", "pdf_max_mb", 40), 40, 0, 2048),
            "keep_files": bool(self._opt("advanced", "keep_files", False)),
            "build_archive": send_archive,
            "archive_format": str(self._opt("delivery", "archive_format", "zip") or "zip"),
            "archive_max_mb": as_int(self._opt("delivery", "archive_max_mb", 40), 40, 0, 2048),
            "encrypt_pdf": bool(self._opt("security", "encrypt_pdf", False)),
            "encrypt_archive": bool(self._opt("security", "encrypt_archive", False)),
            "encrypt_names": bool(self._opt("security", "encrypt_names", False)),
            "password_source": str(
                self._opt("security", "password_source", "随机生成") or "随机生成"
            ),
            "fixed_password": str(self._opt("security", "fixed_password", "") or ""),
            "random_length": as_int(self._opt("security", "random_length", 12), 12, 1, 64),
            "random_digits": bool(self._opt("security", "random_digits", True)),
            "random_lowercase": bool(self._opt("security", "random_lowercase", True)),
            "random_uppercase": bool(self._opt("security", "random_uppercase", True)),
            "random_symbols": bool(self._opt("security", "random_symbols", True)),
            "random_chinese": bool(self._opt("security", "random_chinese", False)),
            "random_symbol_chars": str(
                self._opt("security", "random_symbol_chars", "!@#$%^&*") or ""
            ),
            "chinese_source": str(
                self._opt("security", "chinese_source", "常用汉字") or "常用汉字"
            ),
            "chinese_custom_chars": str(self._opt("security", "chinese_custom_chars", "") or ""),
            "sentence_api_url": str(
                self._opt(
                    "security",
                    "sentence_api_url",
                    "https://v1.hitokoto.cn/?encode=text&charset=utf-8",
                )
                or ""
            ),
            "sentence_max_length": as_int(
                self._opt("security", "sentence_max_length", 16), 16, 1, 64
            ),
            "sentence_keep_punctuation": bool(
                self._opt("security", "sentence_keep_punctuation", False)
            ),
            "date_password_format": str(
                self._opt("security", "date_password_format", "{date}{weekday}")
                or "{date}{weekday}"
            ),
        }

    def _settings(self) -> JmSettings:
        def as_int(value: Any, default: int, low: int, high: int) -> int:
            try:
                return max(low, min(int(value), high))
            except (TypeError, ValueError):
                return default

        domains = self._opt("network", "domain_list", []) or []
        if isinstance(domains, str):
            domains = [line.strip() for line in domains.splitlines() if line.strip()]
        allowed = self._opt("access", "allowed_sessions", []) or []
        if isinstance(allowed, str):
            allowed = [line.strip() for line in allowed.splitlines() if line.strip()]

        send_pdf = bool(self._opt("delivery", "send_pdf", True))
        send_archive = bool(self._opt("delivery", "send_archive", False))
        return JmSettings(
            **self._output_kwargs(send_pdf, send_archive),
            client_impl=str(self._opt("network", "client_impl", "html") or "html"),
            proxy_url=str(self._opt("network", "proxy_url", "") or ""),
            cookies=str(self._opt("network", "cookies", "") or ""),
            timeout=as_int(self._opt("network", "timeout", 20), 20, 5, 120),
            domain_list=[str(d) for d in domains],
            image_threads=as_int(self._opt("network", "image_threads", 8), 8, 1, 32),
            photo_threads=as_int(self._opt("network", "photo_threads", 2), 2, 1, 16),
            retry_times=as_int(self._opt("network", "retry_times", 3), 3, 1, 10),
            send_images=bool(self._opt("delivery", "send_images", True)),
            send_pdf=send_pdf,
            merge_images=bool(self._opt("delivery", "merge_images", True)),
            send_archive=send_archive,
            pages_per_forward=as_int(self._opt("delivery", "pages_per_forward", 8), 8, 1, 50),
            forward_max_mb=as_int(self._opt("delivery", "forward_max_mb", 3), 3, 0, 50),
            send_interval=as_int(self._opt("delivery", "send_interval", 1), 1, 0, 30),
            max_pages=as_int(self._opt("delivery", "max_pages", 0), 0, 0, 100000),
            max_concurrent=as_int(self._opt("basic", "max_concurrent", 1), 1, 1, 3),
            allowed_sessions=[str(x).strip() for x in allowed if str(x).strip()],
            stale_hours=as_int(self._opt("advanced", "stale_hours", 24), 24, 0, 720),
            password_send_mode=str(self._opt("security", "password_send_mode", "文字") or "文字"),
        )

    def _pica_settings(self, settings: JmSettings) -> PicaSettings:
        """哔咔侧配置：账号/密码/代理 + 复用输出加密、发送与下载限额设置。"""
        return PicaSettings(
            **self._output_kwargs(settings.build_pdf, settings.build_archive),
            account=str(self._opt("pica", "account", "") or "").strip(),
            password=str(self._opt("pica", "password", "") or ""),
            proxy_url=str(self._opt("pica", "proxy_url", "") or "").strip(),
            timeout=settings.timeout,
            retries=settings.retry_times,
            image_threads=settings.image_threads,
            max_pages=settings.max_pages,
        )

    def _data_dir(self) -> Path:
        try:
            return StarTools.get_data_dir(PLUGIN_NAME)
        except Exception as exc:  # 框架异常时退回固定相对路径，避免插件整体不可用
            fallback = Path("data") / "plugin_data" / PLUGIN_NAME
            fallback.mkdir(parents=True, exist_ok=True)
            logger.warning(f"[jmcomic] 取不到数据目录（{exc}），回退到 {fallback}")
            return fallback

    # ------------------------------------------------------------------
    # 权限与会话
    # ------------------------------------------------------------------

    @staticmethod
    def _session_keys(event: AstrMessageEvent) -> set[str]:
        keys: set[str] = set()
        for getter in ("get_group_id", "get_sender_id"):
            try:
                value = getattr(event, getter)()
            except Exception:
                value = ""
            if value:
                keys.add(str(value))
        try:
            umo = str(event.unified_msg_origin or "")
        except Exception:
            umo = ""
        if umo:
            keys.add(umo)
        return keys

    def _allowed(self, event: AstrMessageEvent, settings: JmSettings) -> bool:
        if not settings.allowed_sessions:
            return True
        return bool(self._session_keys(event) & set(settings.allowed_sessions))

    # ------------------------------------------------------------------
    # 发送封装
    # ------------------------------------------------------------------

    async def _reply(self, event: AstrMessageEvent, text: str) -> None:
        try:
            await event.send(MessageChain([Plain(text)]))
        except Exception:
            logger.exception("[jmcomic] 发送文本失败")

    def _new_service(self, settings: JmSettings) -> JmService:
        work_root = self._data_dir() / "work"
        work_root.mkdir(parents=True, exist_ok=True)
        return JmService(settings=settings, work_root=work_root, log=logger)

    def _new_pica_service(self, settings: PicaSettings) -> PicaService:
        data_dir = self._data_dir()
        work_root = data_dir / "work"
        work_root.mkdir(parents=True, exist_ok=True)
        return PicaService(
            settings=settings,
            work_root=work_root,
            token_dir=data_dir,
            log=logger,
        )

    async def _send_pages(
        self,
        event: AstrMessageEvent,
        info: AlbumInfo,
        prepared: PreparedAlbum,
        settings: JmSettings,
    ) -> tuple[int, int]:
        """发送图片：默认按页合并转发（不压缩画质），也可逐张发送。

        合并转发时每张卡同时受「页数上限 pages_per_forward」和「原图总量上限
        forward_max_mb」约束，任一超限就另起一条合并转发。
        返回 (成功条数, 失败条数)。
        """
        interval = max(0, settings.send_interval)
        ok = fail = 0
        if not settings.merge_images:
            for page in prepared.pages:
                try:
                    await event.send(MessageChain([Image.fromFileSystem(str(page.path))]))
                    ok += 1
                except Exception:
                    fail += 1
                    logger.exception("[jmcomic] 单张图片发送失败：%s", page.path.name)
                if interval:
                    await asyncio.sleep(interval)
            return ok, fail

        max_bytes = max(0, int(settings.forward_max_mb or 0)) * 1024 * 1024
        cards = plan_forward_cards(
            prepared.pages,
            settings.pages_per_forward,
            album_title=info.name,
            total_pages=len(prepared.pages),
            max_bytes=max_bytes,
        )
        try:
            self_id = str(event.get_self_id() or "")
        except Exception:
            self_id = ""
        uin = self_id or "0"

        nickname = (
            FORWARD_NICKNAME_PICA if getattr(info, "source", "JM") == "PICA" else FORWARD_NICKNAME
        )
        for card in cards:
            content = [Plain(card.header)]
            content.extend(Image.fromFileSystem(str(path)) for path in card.paths)
            node = Node(content=content, name=nickname, uin=uin)
            try:
                await event.send(MessageChain([Nodes([node])]))
                ok += 1
            except Exception:
                fail += 1
                logger.exception("[jmcomic] 合并转发发送失败（%s 页）", len(card.paths))
            await asyncio.sleep(interval)
        return ok, fail

    @staticmethod
    def _file_to_base64_uri(path: Path) -> str:
        """把文件读成 OneBot 支持的 base64:// URI（不写日志）。"""
        return "base64://" + base64.b64encode(path.read_bytes()).decode("ascii")

    async def _send_file(self, event: AstrMessageEvent, file_path: Path) -> str:
        """发送 PDF / 压缩包文件，依次尝试三条路径：

        1. AstrBot 文件消息段（配置了 callback_api_base 时会自动转成 HTTP 链接，
           NapCat 直接下载，跨容器/跨主机也能用）；
        2. OneBot ``upload_*_file`` 传本地路径（同一文件系统时可用）；
        3. OneBot ``upload_*_file`` 传 ``base64://``（NapCat 读不到 AstrBot 路径时的兜底）。

        返回 ``"ok"`` / ``"oversize"``（超过 base64 内联上限，未尝试发送）/ ``"failed"``。
        调用方对 ``"oversize"`` 只记日志并把文件保留到 failed/，不向会话发报错。
        """
        path = Path(file_path)
        name = path.name
        try:
            await event.send(MessageChain([File(name=name, file=str(path))]))
            return "ok"
        except Exception as exc:
            logger.warning("[jmcomic] 文件消息段发送失败，尝试 OneBot 上传接口：%s", exc)

        bot = getattr(event, "bot", None)
        if bot is None:
            return "failed"

        try:
            group_id = event.get_group_id()
            sender_id = event.get_sender_id()
        except Exception:
            group_id, sender_id = "", ""

        async def upload(file_value: str) -> None:
            if group_id:
                await bot.call_action(
                    "upload_group_file",
                    group_id=int(group_id),
                    file=file_value,
                    name=name,
                )
            else:
                await bot.call_action(
                    "upload_private_file",
                    user_id=int(sender_id),
                    file=file_value,
                    name=name,
                )

        try:
            await upload(str(path))
            return "ok"
        except Exception as exc:
            logger.warning(
                "[jmcomic] OneBot 本地路径上传失败（%s），尝试 base64 内联", type(exc).__name__
            )

        try:
            size = path.stat().st_size
        except OSError:
            return "failed"
        if size > FILE_INLINE_MAX_BYTES:
            logger.warning(
                "[jmcomic] 文件过大（%.1f MB），超过 base64 内联上限 %s MB，未发送：%s",
                size / 1024 / 1024,
                FILE_INLINE_MAX_BYTES // 1024 // 1024,
                name,
            )
            return "oversize"
        try:
            file_uri = await asyncio.to_thread(self._file_to_base64_uri, path)
            await upload(file_uri)
            return "ok"
        except Exception as exc:
            # 不打印异常全文：可能回显整段 base64
            logger.warning(
                "[jmcomic] OneBot base64 上传也失败了（%s）：%s", name, type(exc).__name__
            )
            return "failed"

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------

    def _download_semaphore(self, limit: int) -> asyncio.Semaphore:
        """按配置的并发数取（必要时重建）全局下载信号量。"""
        limit = max(1, min(int(limit or 1), 3))
        if self._download_sem is None or self._download_sem_limit != limit:
            self._download_sem = asyncio.Semaphore(limit)
            self._download_sem_limit = limit
        return self._download_sem

    async def _run_guarded(
        self,
        event: AstrMessageEvent,
        label: str,
        runner,
        settings: JmSettings,
    ) -> None:
        """统一处理同会话互斥与全局同时下载数量限制。"""
        try:
            umo = str(event.unified_msg_origin)
        except Exception:
            umo = label
        if umo in self._busy:
            await self._reply(event, "上一个请求还在处理，请等它完成后再发送。")
            return

        self._busy.add(umo)
        try:
            sem = self._download_semaphore(settings.max_concurrent)
            if sem.locked():
                await self._reply(
                    event, f"当前有其他任务在下载，{label} 已排队，轮到后会自动开始。"
                )
            async with sem:
                await runner()
        finally:
            self._busy.discard(umo)

    @staticmethod
    def _forward_config_text(settings: JmSettings) -> str:
        state = "开" if settings.send_images else "关"
        limit = f"{settings.forward_max_mb} MB" if settings.forward_max_mb > 0 else "不限"
        return f"{state}，每条最多 {settings.pages_per_forward} 页 / 原图上限 {limit}"

    @staticmethod
    def _delivery_config_text(settings: JmSettings) -> str:
        parts: list[str] = []
        if settings.send_images:
            parts.append("图片（合并转发）" if settings.merge_images else "图片（逐张发送）")
        if settings.send_pdf:
            parts.append("PDF")
        if settings.send_archive:
            parts.append(f"压缩包（{settings.archive_format}）")
        return "、".join(parts) or "无"

    @staticmethod
    def _security_config_text(settings: JmSettings) -> str:
        targets: list[str] = []
        if settings.send_pdf and settings.encrypt_pdf:
            targets.append("PDF")
        if settings.send_archive and settings.encrypt_archive:
            targets.append("压缩包")
        if targets:
            text = (
                f"{'、'.join(targets)} 已加密（密码来源：{settings.password_source}，"
                f"发送方式：{settings.password_send_mode}）"
            )
        else:
            text = "未启用加密"
        if settings.encrypt_names:
            text += "；输出文件名隐藏：开"
        return text

    @staticmethod
    def _download_start_lines(settings: JmSettings) -> list[str]:
        parts: list[str] = []
        if settings.send_images:
            parts.append("合并转发图片" if settings.merge_images else "逐张发送图片")
        if settings.send_pdf:
            parts.append("发送 PDF")
        if settings.send_archive:
            parts.append(f"发送 {settings.archive_format} 压缩包")
        if not parts:
            return []
        encrypted = (settings.send_pdf and settings.encrypt_pdf) or (
            settings.send_archive and settings.encrypt_archive
        )
        tail = "；加密文件会先发送密码" if encrypted else ""
        return [f"开始下载，完成后{'、'.join(parts)}{tail}。"]

    async def _run_request(self, event: AstrMessageEvent, aid: str) -> None:
        settings = self._settings()
        if not self._allowed(event, settings):
            await self._reply(event, "当前会话未授权使用 JM 下载。")
            return
        if not (settings.send_images or settings.send_pdf or settings.send_archive):
            await self._reply(event, "插件配置里图片、PDF、压缩包发送都已关闭，没有可发送的内容。")
            return
        await self._run_guarded(
            event, f"JM{aid}", lambda: self._process(event, aid, settings), settings
        )

    async def _send_password(
        self,
        event: AstrMessageEvent,
        password: str,
        work_dir: Path,
        settings: JmSettings,
    ) -> None:
        """把密码按配置用文字和/或图片发给用户；密码原文绝不写入日志。"""
        mode = str(settings.password_send_mode or "文字").strip()
        want_image = "图片" in mode
        want_text = "文字" in mode or not want_image
        text = f"🔐 加密文件的密码：\n{password}"
        if want_text:
            await self._reply(event, text)
        if not want_image:
            return
        image_path = Path(work_dir) / "password.png"
        try:
            rendered = await asyncio.to_thread(render_password_image, password, image_path)
            await event.send(MessageChain([Image.fromFileSystem(str(rendered))]))
        except Exception as exc:
            logger.warning("[jmcomic] 密码图片生成/发送失败（%s）", type(exc).__name__)
            if not want_text:
                await self._reply(event, text)

    async def _deliver(
        self,
        event: AstrMessageEvent,
        label: str,
        info: AlbumInfo,
        prepared: PreparedAlbum,
        settings: JmSettings,
        started: float,
    ) -> None:
        """下载完成后统一发送：图片 →（必要时密码）→ PDF / 压缩包 → 失败提示。"""
        if settings.send_images and prepared.pages:
            ok, fail = await self._send_pages(event, info, prepared, settings)
            mode = "合并转发" if settings.merge_images else "图片"
            logger.info("[jmcomic] %s %s发送：成功 %s 条，失败 %s 条", label, mode, ok, fail)
            if fail and not ok:
                await self._reply(
                    event,
                    f"{mode}发送失败（共 {fail} 条）。可能是当前平台不支持或图片过多，详情见日志。",
                )

        files: list[Path] = []
        if settings.send_pdf:
            files.extend(prepared.pdfs)
        if settings.send_archive:
            files.extend(prepared.archives)

        if files and prepared.password:
            await self._send_password(event, prepared.password, prepared.work_dir, settings)

        failed_files: list[Path] = []
        oversize_files: list[Path] = []
        for file_path in files:
            status = await self._send_file(event, file_path)
            if status == "oversize":
                oversize_files.append(file_path)
            elif status != "ok":
                failed_files.append(file_path)
            await asyncio.sleep(max(0, settings.send_interval))
        if failed_files:
            kept = await asyncio.to_thread(self._keep_failed_files, failed_files)
            await self._reply(
                event,
                "文件发送失败（平台限制，或 NapCat 读不到 AstrBot 的本地文件）。"
                "若 NapCat 与 AstrBot 不在同一容器/主机，请在 AstrBot 配置里设置 "
                "callback_api_base（填 NapCat 能访问到的 AstrBot 地址，例如 "
                "http://<AstrBot容器名>:6185）。" + (f"文件已保留在服务器：{kept}" if kept else ""),
            )
        if oversize_files:
            # 超出大小只记日志并保留文件，不再往会话里发报错消息。
            kept = await asyncio.to_thread(self._keep_failed_files, oversize_files)
            logger.warning(
                "[jmcomic] %s 有 %s 个文件超过发送上限未发出，已保留：%s",
                label,
                len(oversize_files),
                kept,
            )

        notes: list[str] = []
        if prepared.failed_chapters or prepared.failed_images:
            notes.append(
                f"有 {prepared.failed_chapters} 个章节、{prepared.failed_images} 页下载失败，"
                "已发送其余内容。"
            )
        if notes:
            await self._reply(event, "注意：" + " ".join(notes))

        logger.info(
            "[jmcomic] %s 处理完成：%s 页，%s 个 PDF，%s 个压缩包，耗时 %.1fs",
            label,
            len(prepared.pages),
            len(prepared.pdfs),
            len(prepared.archives),
            time.perf_counter() - started,
        )

    async def _process(self, event: AstrMessageEvent, aid: str, settings: JmSettings) -> None:
        service = self._new_service(settings)
        if settings.stale_hours > 0 and not settings.keep_files:
            try:
                await asyncio.to_thread(
                    cleanup_stale_work_dirs, service.work_root, settings.stale_hours, logger
                )
            except Exception:
                logger.warning("[jmcomic] 清理过期临时目录失败", exc_info=True)

        prepared: PreparedAlbum | None = None
        try:
            started = time.perf_counter()
            try:
                handle = await asyncio.to_thread(service.fetch_album, aid)
            except Exception as exc:
                logger.warning("[jmcomic] 查询 JM%s 失败：%s", aid, exc)
                await self._reply(event, f"查询 JM{aid} 失败：{friendly_error(exc)}")
                return

            info = handle.info
            logger.info(
                "[jmcomic] 查询成功 JM%s → 编号 %s，%s 章 %s 页",
                aid,
                info.album_id,
                info.chapter_count,
                info.page_count,
            )

            lines = [format_album_summary(info)]
            if settings.max_pages > 0 and info.page_count > settings.max_pages:
                lines.append(
                    f"页数 {info.page_count} 超过插件上限 {settings.max_pages}，已拒绝下载。"
                    "可在插件配置里调大「单本页数上限」。"
                )
                await self._reply(event, "\n".join(lines))
                return

            lines.extend(self._download_start_lines(settings))
            await self._reply(event, "\n".join(lines))

            try:
                prepared = await asyncio.to_thread(service.download, handle)
            except Exception as exc:
                logger.exception("[jmcomic] JM%s 下载失败", aid)
                await self._reply(event, f"JM{aid} 下载失败：{friendly_error(exc)}")
                return

            await self._deliver(event, f"JM{aid}", info, prepared, settings, started)
        finally:
            if prepared is not None and not settings.keep_files:
                await asyncio.to_thread(shutil.rmtree, str(prepared.work_dir), True)

    async def _run_pica_request(self, event: AstrMessageEvent, target: tuple[str, str]) -> None:
        settings = self._settings()
        if not self._allowed(event, settings):
            await self._reply(event, "当前会话未授权使用下载功能。")
            return
        kind, value = target
        if kind == "id" and not (
            settings.send_images or settings.send_pdf or settings.send_archive
        ):
            await self._reply(event, "插件配置里图片、PDF、压缩包发送都已关闭，没有可发送的内容。")
            return
        label = f"哔咔{value}" if kind == "id" else f"哔咔搜索「{shorten(value, 12)}」"
        await self._run_guarded(
            event,
            label,
            lambda: self._process_pica(event, target, settings),
            settings,
        )

    async def _process_pica(
        self,
        event: AstrMessageEvent,
        target: tuple[str, str],
        settings: JmSettings,
    ) -> None:
        pica_settings = self._pica_settings(settings)
        service = self._new_pica_service(pica_settings)
        kind, value = target

        if not service.auth.configured:
            await self._reply(
                event,
                "尚未配置哔咔账号：请在 AstrBot 插件配置的「哔咔」分组填写账号邮箱和密码后再试。",
            )
            return

        if kind == "keyword":
            try:
                result = await asyncio.to_thread(service.search, value)
            except Exception as exc:
                logger.warning("[jmcomic] 哔咔搜索「%s」失败：%s", value, exc)
                await self._reply(event, f"哔咔搜索失败：{friendly_pica_error(exc)}")
                return
            await self._reply(event, format_pica_search(result, value))
            return

        cid = value
        if settings.stale_hours > 0 and not settings.keep_files:
            try:
                await asyncio.to_thread(
                    cleanup_stale_work_dirs, service.work_root, settings.stale_hours, logger
                )
            except Exception:
                logger.warning("[jmcomic] 清理过期临时目录失败", exc_info=True)

        prepared: PreparedAlbum | None = None
        try:
            started = time.perf_counter()
            try:
                handle = await asyncio.to_thread(service.fetch_comic, cid)
            except Exception as exc:
                logger.warning("[jmcomic] 查询哔咔%s 失败：%s", cid, exc)
                await self._reply(event, f"查询哔咔 {cid} 失败：{friendly_pica_error(exc)}")
                return

            info = handle.info
            logger.info(
                "[jmcomic] 查询成功 哔咔%s → %s，%s 章 %s 页",
                cid,
                info.album_id,
                info.chapter_count,
                info.page_count,
            )

            lines = [format_pica_summary(info)]
            if settings.max_pages > 0 and info.page_count > settings.max_pages:
                lines.append(
                    f"页数 {info.page_count} 超过插件上限 {settings.max_pages}，已拒绝下载。"
                    "可在插件配置里调大「单本页数上限」。"
                )
                await self._reply(event, "\n".join(lines))
                return

            lines.extend(self._download_start_lines(settings))
            await self._reply(event, "\n".join(lines))

            try:
                prepared = await asyncio.to_thread(service.download, handle)
            except Exception as exc:
                logger.exception("[jmcomic] 哔咔%s 下载失败", cid)
                await self._reply(event, f"哔咔{cid} 下载失败：{friendly_pica_error(exc)}")
                return

            await self._deliver(event, f"哔咔{cid}", info, prepared, settings, started)
        finally:
            if prepared is not None and not settings.keep_files:
                await asyncio.to_thread(shutil.rmtree, str(prepared.work_dir), True)

    def _keep_failed_files(self, files: list[Path]) -> str:
        """把发送失败的 PDF / 压缩包挪到 failed 目录，避免随工作目录一起被清掉。"""
        target_dir = self._data_dir() / "failed"
        target_dir.mkdir(parents=True, exist_ok=True)
        kept: list[str] = []
        for item in files:
            try:
                dst = target_dir / item.name
                shutil.move(str(item), str(dst))
                kept.append(str(dst))
            except Exception:
                logger.exception("[jmcomic] 保留失败文件出错：%s", item)
        return "; ".join(kept)

    async def _safe_run(self, event: AstrMessageEvent, aid: str) -> None:
        """指令入口的统一兜底：任何意外异常都不让事件继续流向 LLM。"""
        try:
            await self._run_request(event, aid)
        except Exception:
            logger.exception("[jmcomic] 处理 JM%s 时发生未预期异常", aid)
            await self._reply(event, f"处理 JM{aid} 时发生内部错误，详情见日志。")
        finally:
            event.stop_event()

    async def _safe_run_pica(self, event: AstrMessageEvent, target: tuple[str, str]) -> None:
        """哔咔指令入口的统一兜底。"""
        label = f"哔咔{target[1]}" if target[0] == "id" else f"哔咔搜索「{shorten(target[1], 12)}」"
        try:
            await self._run_pica_request(event, target)
        except Exception:
            logger.exception("[jmcomic] 处理 %s 时发生未预期异常", label)
            await self._reply(event, f"处理 {label} 时发生内部错误，详情见日志。")
        finally:
            event.stop_event()

    # ------------------------------------------------------------------
    # 事件入口
    # ------------------------------------------------------------------

    @filter.command("jm", alias={"禁漫"})
    async def jm_command(self, event: AstrMessageEvent) -> None:
        """手动下载：/jm <号码>。"""
        aid = parse_album_id(event.get_message_str() or "")
        if aid is None:
            await self._reply(event, "用法：/jm 号码\n例如：/jm 422866")
            event.stop_event()
            return
        await self._safe_run(event, aid)

    @filter.regex(r"(?i)^\s*[/!#]?(?:jm|禁漫)\d{1,10}\s*$")
    async def on_compact_command(self, event: AstrMessageEvent) -> None:
        """支持 /jm123456、/jm422866 这类前缀与号码之间没有空格的写法。"""
        aid = parse_album_id(event.get_message_str() or "")
        if aid is None:
            return
        await self._safe_run(event, aid)

    @filter.regex(r"^\s*\d{1,10}\s*$")
    async def on_plain_number(self, event: AstrMessageEvent) -> None:
        """私聊里直接发号码触发（可在配置中关闭）。"""
        if not bool(self._opt("basic", "plain_id_in_private", True)):
            return
        try:
            if not event.is_private_chat():
                return
        except Exception:
            return
        if not self._allowed(event, self._settings()):
            return
        aid = parse_album_id(event.get_message_str() or "")
        if aid is None:
            return
        await self._safe_run(event, aid)

    # ------------------------------------------------------------------
    # 哔咔（Picacomic）入口
    # ------------------------------------------------------------------

    @filter.command("pica", alias={"哔咔"})
    async def pica_command(self, event: AstrMessageEvent) -> None:
        """哔咔入口：/pica <关键词> 搜索，/pica <ID 或链接> 下载整本。"""
        target = parse_pica_target(event.get_message_str() or "")
        if target is None:
            await self._reply(
                event,
                "用法：\n"
                "• /pica <关键词> —— 搜索作品，返回 ID\n"
                "• /pica <24位ID> —— 下载整本（也支持 /pica <pica.life 链接>）\n"
                "• /picahelp —— 查看哔咔配置与说明",
            )
            event.stop_event()
            return
        await self._safe_run_pica(event, target)

    @filter.regex(r"(?i)^\s*[/!#]?(?:pica|哔咔)[0-9a-f]{24}\s*$")
    async def on_compact_pica_command(self, event: AstrMessageEvent) -> None:
        """支持 /pica5c4a... 这类前缀与 ID 之间没有空格的写法。"""
        target = parse_pica_target(event.get_message_str() or "")
        if target is None or target[0] != "id":
            return
        await self._safe_run_pica(event, target)

    @filter.regex(r"^\s*[0-9a-fA-F]{24}\s*$")
    async def on_plain_pica_id(self, event: AstrMessageEvent) -> None:
        """私聊里直接发 24 位哔咔作品 ID 触发（与 JM 纯数字共用一个开关）。"""
        if not bool(self._opt("basic", "plain_id_in_private", True)):
            return
        try:
            if not event.is_private_chat():
                return
        except Exception:
            return
        text = event.get_message_str() or ""
        if not is_pica_id(text):
            return
        if not self._allowed(event, self._settings()):
            return
        target = parse_pica_target(text)
        if target is None or target[0] != "id":
            return
        await self._safe_run_pica(event, target)

    @filter.command("picahelp")
    async def pica_help(self, event: AstrMessageEvent) -> None:
        """查看哔咔用法与当前配置。"""
        settings = self._settings()
        pica_settings = self._pica_settings(settings)
        account_state = (
            "已配置" if pica_settings.account and pica_settings.password else "未配置（必须先配置）"
        )
        proxy_state = "已配置" if pica_settings.proxy_url.strip() else "未配置（直连/环境代理）"
        lines = [
            "哔咔（Picacomic）用法：",
            "• /pica 关键词 —— 搜索并返回作品 ID、标题、作者",
            "• /pica 24位ID —— 下载整本：先回名称，再合并转发图片、单独发 PDF",
            "• /pica <分享链接> —— 自动识别链接里的 24 位作品 ID",
            "• 私聊里可直接发送 24 位作品 ID"
            + ("" if bool(self._opt("basic", "plain_id_in_private", True)) else "（当前已关闭）"),
            "",
            "当前配置：",
            f"• 账号：{account_state}",
            f"• 代理：{proxy_state}",
            f"• 发送内容：{self._delivery_config_text(settings)}",
            f"• 图片：{self._forward_config_text(settings)}",
            f"• PDF：{'开' if settings.send_pdf else '关'}"
            + f"（单卷上限 {settings.pdf_max_mb} MB，最高按 40 MB 生效，超限先自动压缩再拆卷）",
            f"• 压缩包：{'开' if settings.send_archive else '关'}"
            + f"（{settings.archive_format} 格式，单卷上限 {settings.archive_max_mb} MB，最高按 40 MB 生效）",
            f"• 加密：{self._security_config_text(settings)}",
            "• 网络：哔咔接口 picaapi.picacomic.com，国内一般可直连",
            "• 发送 / 加密 / 密码相关设置只能在 AstrBot 插件配置中修改",
        ]
        if settings.allowed_sessions:
            lines.append(f"• 访问白名单：{len(settings.allowed_sessions)} 个会话")
        await self._reply(event, "\n".join(lines))
        event.stop_event()

    @filter.command("jmhelp")
    async def jm_help(self, event: AstrMessageEvent) -> None:
        """查看用法与当前配置。"""
        settings = self._settings()
        proxy_state = "已配置" if settings.proxy_url.strip() else "未配置（直连/环境代理）"
        lines = [
            "JM 漫画下载用法：",
            "• 群聊/私聊：/jm 号码（别名 /禁漫；也支持 /jm号码 无空格）",
            "• 私聊里可直接发送纯数字号码"
            + ("" if bool(self._opt("basic", "plain_id_in_private", True)) else "（当前已关闭）"),
            "",
            "当前配置：",
            f"• 客户端：{settings.client_impl}",
            f"• 代理：{proxy_state}",
            f"• Cookie：{'已配置' if settings.cookies.strip() else '未配置（仅登录可见的内容会失败）'}",
            f"• 同时下载：{settings.max_concurrent} 个任务",
            f"• 发送内容：{self._delivery_config_text(settings)}",
            f"• 图片：{self._forward_config_text(settings)}",
            f"• PDF：{'开' if settings.send_pdf else '关'}"
            + f"（单卷上限 {settings.pdf_max_mb} MB，最高按 40 MB 生效，超限先自动压缩再拆卷）",
            f"• 压缩包：{'开' if settings.send_archive else '关'}"
            + f"（{settings.archive_format} 格式，单卷上限 {settings.archive_max_mb} MB，最高按 40 MB 生效）",
            f"• 加密：{self._security_config_text(settings)}",
        ]
        if settings.allowed_sessions:
            lines.append(f"• 访问白名单：{len(settings.allowed_sessions)} 个会话")
        lines.append("• 网络自检：/jmnet")
        lines.append("• 哔咔（Picacomic）：/picahelp")
        lines.append("• 发送 / 加密 / 密码相关设置只能在 AstrBot 插件配置中修改")
        await self._reply(event, "\n".join(lines))
        event.stop_event()

    @filter.command("jmnet")
    async def jm_net(self, event: AstrMessageEvent) -> None:
        """网络自检：判断当前能否直连 JM 域名、是否需要代理。"""
        settings = self._settings()
        service = self._new_service(settings)
        try:
            results = await asyncio.to_thread(service.probe_network)
        except Exception as exc:
            await self._reply(event, f"网络自检失败：{friendly_error(exc)}")
            event.stop_event()
            return

        proxy_state = "已配置的代理" if settings.proxy_url.strip() else "未配置代理（直连）"
        lines = [f"🔌 JM 网络自检（客户端 {settings.client_impl}，{proxy_state}）"]
        for label, target, ok, detail in results:
            mark = "✅" if ok else "❌"
            lines.append(f"{mark} {label} {target} → {detail}")
        # 结论只看当前客户端真正依赖的入口：html 看发布页/跳转页/网页，api 看接口域名
        is_api = settings.client_impl.strip().lower() == "api"
        relevant = {"接口"} if is_api else {"发布页", "跳转页", "网页"}
        relevant_ok = any(item[2] for item in results if item[0] in relevant)
        if relevant_ok:
            lines.append(
                f"结论：{settings.client_impl} 客户端依赖的入口至少有一个可达，通常无需代理。"
            )
        else:
            lines.append(
                f"结论：{settings.client_impl} 客户端依赖的入口全部不可达。"
                "请在插件配置的「网络 → 代理地址」填入可用 HTTP/SOCKS 代理后再试；"
                "也可以切换客户端类型（html / api）后重新自检。"
            )
        await self._reply(event, "\n".join(lines))
        event.stop_event()
