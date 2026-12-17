"""JM 漫画下载插件（AstrBot）。

把开源的 jmcomic 库包成一个 QQ 机器人插件：

1. 用户发送号码（``/jm 422866``，或私聊里直接发数字）；
2. 插件先查回名称/作者/页数并回复；
3. 下载图片后，用 QQ 合并转发发送图片；
4. 另把图片合成 PDF，作为文件单独发送。

实现约束（与 AstrBot 插件规范对齐）：
* 日志只从 ``astrbot.api.logger`` 导入，不碰标准库 logging；
* 网络与下载等阻塞调用全部丢进 ``asyncio.to_thread``，不卡事件循环；
* 临时文件写在插件数据目录 ``data/plugin_data/<插件名>/work`` 下，默认发完即删。
"""

from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import File, Image, Node, Nodes, Plain
from astrbot.api.star import Context, Star, StarTools

from .jm.models import AlbumInfo, PreparedAlbum
from .jm.service import JmService, JmSettings, cleanup_stale_work_dirs, friendly_error
from .jm.utils import format_album_summary, parse_album_id, plan_forward_cards

PLUGIN_NAME = "astrbot_plugin_jmcomic"
PLUGIN_VERSION = "v1.1.0"

# 合并转发节点里的发送者昵称；QQ 号优先取机器人自己的 QQ 号。
FORWARD_NICKNAME = "JM"


class JmComicPlugin(Star):
    """JM 漫画下载：发号码 → 回名称 → 合并转发图片 + 单独发 PDF。"""

    def __init__(self, context: Context, config: Any = None) -> None:
        super().__init__(context)
        self.config = config or {}
        self._busy: set[str] = set()
        self._download_sem: asyncio.Semaphore | None = None
        self._download_sem_limit = 0
        logger.info("[jmcomic] 插件已加载，版本 %s", PLUGIN_VERSION)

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
        return JmSettings(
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
            build_pdf=send_pdf,
            pages_per_forward=as_int(self._opt("delivery", "pages_per_forward", 8), 8, 1, 50),
            send_interval=as_int(self._opt("delivery", "send_interval", 1), 1, 0, 30),
            pdf_max_mb=as_int(self._opt("delivery", "pdf_max_mb", 50), 50, 0, 2048),
            max_pages=as_int(self._opt("delivery", "max_pages", 0), 0, 0, 100000),
            max_concurrent=as_int(self._opt("basic", "max_concurrent", 1), 1, 1, 3),
            allowed_sessions=[str(x).strip() for x in allowed if str(x).strip()],
            keep_files=bool(self._opt("advanced", "keep_files", False)),
            stale_hours=as_int(self._opt("advanced", "stale_hours", 24), 24, 0, 720),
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

    async def _send_pages(
        self,
        event: AstrMessageEvent,
        info: AlbumInfo,
        prepared: PreparedAlbum,
        settings: JmSettings,
    ) -> tuple[int, int]:
        """把图片按批用合并转发发出。返回 (成功条数, 失败条数)。"""
        cards = plan_forward_cards(
            prepared.pages,
            settings.pages_per_forward,
            album_title=info.name,
            total_pages=len(prepared.pages),
        )
        try:
            self_id = str(event.get_self_id() or "")
        except Exception:
            self_id = ""
        uin = self_id or "0"

        ok = fail = 0
        for card in cards:
            content = [Plain(card.header)]
            content.extend(Image.fromFileSystem(str(p)) for p in card.paths)
            node = Node(content=content, name=FORWARD_NICKNAME, uin=uin)
            try:
                await event.send(MessageChain([Nodes([node])]))
                ok += 1
            except Exception:
                fail += 1
                logger.exception("[jmcomic] 合并转发发送失败（%s 页）", len(card.paths))
            await asyncio.sleep(max(0, settings.send_interval))
        return ok, fail

    async def _send_pdf(self, event: AstrMessageEvent, pdf: Path) -> bool:
        """优先走 AstrBot 的文件消息段；失败时退回 OneBot 上传接口。"""
        name = pdf.name
        try:
            await event.send(MessageChain([File(name=name, file=str(pdf))]))
            return True
        except Exception as exc:
            logger.warning("[jmcomic] 文件消息段发送失败，尝试 OneBot 上传接口：%s", exc)

        bot = getattr(event, "bot", None)
        if bot is None:
            return False

        try:
            group_id = event.get_group_id()
            if group_id:
                await bot.call_action(
                    "upload_group_file",
                    group_id=int(group_id),
                    file=str(pdf),
                    name=name,
                )
            else:
                await bot.call_action(
                    "upload_private_file",
                    user_id=int(event.get_sender_id()),
                    file=str(pdf),
                    name=name,
                )
            return True
        except Exception:
            logger.exception("[jmcomic] OneBot 文件上传也失败了：%s", name)
            return False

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

    async def _run_request(self, event: AstrMessageEvent, aid: str) -> None:
        settings = self._settings()
        if not self._allowed(event, settings):
            await self._reply(event, "当前会话未授权使用 JM 下载。")
            return
        if settings.send_images is False and settings.send_pdf is False:
            await self._reply(event, "插件配置里图片与 PDF 发送都已关闭，没有可发送的内容。")
            return

        try:
            umo = str(event.unified_msg_origin)
        except Exception:
            umo = aid
        if umo in self._busy:
            await self._reply(event, "上一个请求还在处理，请等它完成后再发送。")
            return

        self._busy.add(umo)
        try:
            sem = self._download_semaphore(settings.max_concurrent)
            if sem.locked():
                await self._reply(
                    event, f"当前有其他任务在下载，JM{aid} 已排队，轮到后会自动开始。"
                )
            async with sem:
                await self._process(event, aid, settings)
        finally:
            self._busy.discard(umo)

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

            if not settings.send_images:
                lines.append("开始下载并生成 PDF，完成后单独发送。")
            elif not settings.send_pdf:
                lines.append("开始下载，完成后用合并转发发送图片。")
            else:
                lines.append("开始下载，稍后先合并转发图片，再单独发送 PDF。")
            await self._reply(event, "\n".join(lines))

            try:
                prepared = await asyncio.to_thread(service.download, handle)
            except Exception as exc:
                logger.exception("[jmcomic] JM%s 下载失败", aid)
                await self._reply(event, f"JM{aid} 下载失败：{friendly_error(exc)}")
                return

            if settings.send_images and prepared.pages:
                ok, fail = await self._send_pages(event, info, prepared, settings)
                logger.info("[jmcomic] JM%s 合并转发：成功 %s 条，失败 %s 条", aid, ok, fail)
                if fail and not ok:
                    await self._reply(
                        event,
                        f"合并转发发送失败（共 {fail} 条）。可能是当前平台不支持或图片过多，"
                        "详情见日志。",
                    )

            if settings.send_pdf and prepared.pdfs:
                failed_pdfs: list[Path] = []
                for pdf in prepared.pdfs:
                    if not await self._send_pdf(event, pdf):
                        failed_pdfs.append(pdf)
                    await asyncio.sleep(max(0, settings.send_interval))
                if failed_pdfs:
                    kept = await asyncio.to_thread(self._keep_failed_pdfs, failed_pdfs, settings)
                    await self._reply(
                        event,
                        "PDF 发送失败（可能超出本群/私聊的文件大小限制）。"
                        + (f"文件已保留在服务器：{kept}" if kept else ""),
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
                "[jmcomic] JM%s 处理完成：%s 页，%s 个 PDF，耗时 %.1fs",
                aid,
                len(prepared.pages),
                len(prepared.pdfs),
                time.perf_counter() - started,
            )
        finally:
            if prepared is not None and not settings.keep_files:
                await asyncio.to_thread(shutil.rmtree, str(prepared.work_dir), True)

    def _keep_failed_pdfs(self, pdfs: list[Path], settings: JmSettings) -> str:
        """把发送失败的 PDF 挪到 failed 目录，避免随工作目录一起被清掉。"""
        target_dir = self._data_dir() / "failed"
        target_dir.mkdir(parents=True, exist_ok=True)
        kept: list[str] = []
        for pdf in pdfs:
            try:
                dst = target_dir / pdf.name
                shutil.move(str(pdf), str(dst))
                kept.append(str(dst))
            except Exception:
                logger.exception("[jmcomic] 保留失败 PDF 出错：%s", pdf)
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
            f"• 合并转发图片：{'开' if settings.send_images else '关'}"
            + f"，每条 {settings.pages_per_forward} 页",
            f"• 单独发送 PDF：{'开' if settings.send_pdf else '关'}"
            + f"，单卷上限 {settings.pdf_max_mb} MB（0 为不限制）",
        ]
        if settings.allowed_sessions:
            lines.append(f"• 访问白名单：{len(settings.allowed_sessions)} 个会话")
        lines.append("• 网络自检：/jmnet")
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
