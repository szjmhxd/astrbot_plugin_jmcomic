"""哔咔相关的纯函数：目标解析、图片地址拼接、摘要与搜索结果文案。"""

from __future__ import annotations

import re

from ..jm.utils import shorten

# 指令前缀：/pica、!pica、禁漫 style 的 /哔咔 等
_CMD_PREFIX_RE = re.compile(r"^\s*[/!#]?(?:picacomic|pica|哔咔)\s*", re.IGNORECASE)
_HEX_ID_RE = re.compile(r"^[0-9a-fA-F]{24}$")
# 分享链接里常见的路径：/comics/<id>、/eps/<id> 等
_URL_ID_RE = re.compile(r"(?i)/(?:comics?|eps?|album)/([0-9a-f]{24})(?:[/?#]|$)")
_ANY_HEX_RE = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{24}(?![0-9a-f])")


def is_pica_id(text: str) -> bool:
    return bool(_HEX_ID_RE.match(str(text or "").strip()))


def parse_pica_target(text: str) -> tuple[str, str] | None:
    """解析指令参数，返回 ``("id", 24位ID)`` / ``("keyword", 关键词)`` / ``None``。

    支持 ``/pica <ID>``、``/pica<ID>``、``/pica <关键词>``、``/pica <分享链接>``。
    ``/pica`` 后面什么都没填时返回 None。
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    body = _CMD_PREFIX_RE.sub("", raw, count=1).strip()
    if not body:
        return None
    if _HEX_ID_RE.match(body):
        return "id", body.lower()
    match = _URL_ID_RE.search(body)
    if match:
        return "id", match.group(1).lower()
    if body.lower().startswith(("http://", "https://")):
        fallback = _ANY_HEX_RE.search(body)
        if fallback:
            return "id", fallback.group(0).lower()
    return "keyword", body


def pick_image_paths(media: dict) -> list[str]:
    """从章节图片的 ``media`` 中取候选 path（新版 files 在前，旧版 path 兜底）。"""
    candidates: list[str] = []
    files = media.get("files") or []
    if isinstance(files, (list, tuple)):
        for item in files:
            if isinstance(item, str) and item and item not in candidates:
                candidates.append(item)
    path = media.get("path")
    if isinstance(path, str) and path and path not in candidates:
        candidates.append(path)
    return candidates


def build_image_url(file_server: str, path: str) -> str:
    """拼接哔咔图片地址：``{fileServer}/static/{path}``。"""
    raw_path = str(path or "").strip()
    if not raw_path:
        raise ValueError("图片 path 为空")
    if raw_path.lower().startswith(("http://", "https://")):
        return raw_path
    server = str(file_server or "").strip().rstrip("/")
    if not server:
        raise ValueError("图片 fileServer 为空")
    return f"{server}/static/{raw_path.lstrip('/')}"


def format_pica_summary(info: object) -> str:
    """把 AlbumInfo 排成与 JM 风格一致的查询结果文案。"""
    name = shorten(getattr(info, "name", "") or "（无标题）", 120)
    authors = getattr(info, "authors", []) or []
    author_text = "、".join(str(a) for a in authors[:3] if str(a).strip()) or "未知"
    if len(authors) > 3:
        author_text += " 等"
    requested = getattr(info, "requested_id", "")
    page_count = int(getattr(info, "page_count", 0) or 0)
    chapter_count = int(getattr(info, "chapter_count", 0) or 0)
    pages_text = f" · 共 {page_count} 页" if page_count > 0 else " · 页数下载时统计"
    return (
        f"📖 哔咔 {requested}\n"
        f"名称：{name}\n"
        f"作者：{author_text}\n"
        f"章节：{chapter_count} 章{pages_text}"
    )


def format_pica_search(result: dict, keyword: str, max_items: int = 8) -> str:
    """格式化搜索结果：列出标题、ID、作者与爱心数，方便再发 ID 下载。"""
    docs = list((result or {}).get("docs") or [])[: max(1, int(max_items))]
    if not docs:
        return f"🔍 哔咔没有搜到「{shorten(keyword, 30)}」相关的作品。"
    total = int((result or {}).get("total") or len(docs))
    lines = [f"🔍 哔咔搜索：{shorten(keyword, 30)}（共 {total} 条，显示前 {len(docs)} 条）"]
    for index, comic in enumerate(docs, 1):
        if not isinstance(comic, dict):
            continue
        title = shorten(comic.get("title") or "未知标题", 40)
        comic_id = str(comic.get("_id") or "?")
        author = shorten(comic.get("author") or "未知", 18)
        likes = comic.get("totalLikes") or comic.get("likesCount") or 0
        lines.append(f"{index}. {title}\n   ID: {comic_id} ｜ 作者：{author} ｜ ❤ {likes}")
    lines.append("用法：/pica <ID> 下载整本（先回名称，再合并转发图片 + 单独发 PDF）")
    return "\n".join(lines)
