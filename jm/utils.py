"""纯函数工具：号码解析、文件名清理、摘要文案、合并转发分片。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from .models import ForwardCard, PageRef

# 指令前缀：/jm、!jm、禁漫 等；后面跟号码
_CMD_PREFIX_RE = re.compile(r"^[/!#]?(?:jm|j\s*m|禁漫)\s*", re.IGNORECASE)
_ID_RE = re.compile(r"^[Jj]?[Mm]?[-_#\s]*(\d{1,10})$")

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WHITESPACE_RE = re.compile(r"\s+")
_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}


def parse_album_id(text: str) -> str | None:
    """从消息文本中解析 JM 号码。

    支持 ``422866``、``JM422866``、``/jm 422866``、``/禁漫 422866``。
    只接受整段文本（去掉指令前缀后）就是号码的情况，避免把聊天里的普通数字误判成车号。
    """
    if not text:
        return None
    stripped = str(text).strip()
    if not stripped:
        return None
    body = _CMD_PREFIX_RE.sub("", stripped, count=1).strip()
    match = _ID_RE.match(body)
    if match is None:
        return None
    aid = int(match.group(1))
    if aid <= 0:
        return None
    return str(aid)


def parse_cookies(raw: str) -> dict[str, str]:
    """把浏览器复制的 ``k=v; k2=v2`` Cookie 字符串解析成字典。

    空项、没有 ``=`` 的碎片会被跳过；值为空也保留（某些站点用空值占位）。
    """
    cookies: dict[str, str] = {}
    for part in str(raw or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, _, value = part.partition("=")
        key = key.strip()
        if key:
            cookies[key] = value.strip()
    return cookies


def sanitize_filename(text: str, max_len: int = 80) -> str:
    """清理成 Windows / Linux 都能落盘的文件名片段。"""
    raw = str(text or "")
    cleaned = _INVALID_FILENAME_CHARS.sub("_", raw)
    cleaned = re.sub(r"_+", "_", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "未命名"
    if cleaned.upper() in _RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .")
    return cleaned or "未命名"


def shorten(text: str, limit: int = 48) -> str:
    """把长标题截断成适合放进转发卡片头部的长度。"""
    value = _WHITESPACE_RE.sub(" ", str(text or "")).strip()
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)].rstrip() + "…"


def format_album_summary(info: object) -> str:
    """把 AlbumInfo 排成回复给用户的文字。"""
    name = shorten(getattr(info, "name", "") or "（无标题）", 120)
    authors = getattr(info, "authors", []) or []
    author_text = "、".join(str(a) for a in authors[:3] if str(a).strip()) or "未知"
    if len(authors) > 3:
        author_text += " 等"
    requested = getattr(info, "requested_id", "")
    page_count = int(getattr(info, "page_count", 0) or 0)
    chapter_count = int(getattr(info, "chapter_count", 0) or 1)
    return (
        f"📖 JM{requested}\n"
        f"名称：{name}\n"
        f"作者：{author_text}\n"
        f"章节：{chapter_count} 章 · 共 {page_count} 页"
    )


def _file_bytes(path: Path) -> int:
    """取原图字节数；文件不存在（如离线单测的假路径）按 0 处理。"""
    try:
        return max(0, int(Path(path).stat().st_size))
    except OSError:
        return 0


def plan_forward_cards(
    pages: Sequence[PageRef],
    pages_per_card: int,
    album_title: str = "",
    total_pages: int = 0,
    max_bytes: int = 0,
) -> list[ForwardCard]:
    """把已下载的图片切片成合并转发卡片（不改画质，只拆条）。

    两个上限任一触发就开下一张卡：
    - ``pages_per_card``：每卡最多页数；
    - ``max_bytes``：每卡原图总字节数上限（0 不限）。超过时自动拆成更多条合并转发，
      单张原图本身就超过上限时也会单独成卡发送。

    卡片头部包含：标题、页范围；若整卡都来自同一章节，再补上章节名。
    """
    per = max(1, int(pages_per_card or 1))
    total = int(total_pages or len(pages))
    budget = max(0, int(max_bytes or 0))
    title = shorten(album_title, 40)
    cards: list[ForwardCard] = []

    def build(chunk: list[PageRef], start: int) -> ForwardCard:
        head = f"📖 {title + ' · ' if title else ''}第 {start + 1}-{start + len(chunk)} 页 / 共 {total} 页"
        chapter_titles = {p.chapter_title.strip() for p in chunk if p.chapter_title.strip()}
        if len(chapter_titles) == 1:
            chapter_title = shorten(chapter_titles.pop(), 40)
            if chapter_title and chapter_title != title:
                head += f"\n{chapter_title}"
        return ForwardCard(header=head, paths=[p.path for p in chunk])

    chunk: list[PageRef] = []
    chunk_bytes = 0
    start = 0
    for index, page in enumerate(pages):
        size = _file_bytes(page.path)
        over_count = len(chunk) >= per
        over_size = bool(budget and chunk and chunk_bytes + size > budget)
        if chunk and (over_count or over_size):
            cards.append(build(chunk, start))
            chunk = []
            chunk_bytes = 0
            start = index
        chunk.append(page)
        chunk_bytes += size
    if chunk:
        cards.append(build(chunk, start))
    return cards
