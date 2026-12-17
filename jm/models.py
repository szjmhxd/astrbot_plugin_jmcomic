"""插件内部传递的数据结构（不依赖 AstrBot 与 jmcomic，方便离线单测）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(slots=True)
class AlbumInfo:
    """一次查询得到的作品信息。"""

    requested_id: str
    album_id: str
    name: str
    authors: list[str]
    page_count: int
    chapter_count: int
    source: str = "JM"


@dataclass(slots=True)
class AlbumHandle:
    """查询结果：对外展示的 info + 交给下载步骤的原始 jmcomic 实体。"""

    info: AlbumInfo
    raw: object = field(repr=False)


@dataclass(slots=True)
class PageRef:
    """一张已下载的图片及其所属章节。"""

    path: Path
    chapter_index: int
    chapter_title: str
    page_index: int


@dataclass(slots=True)
class PreparedAlbum:
    """下载与输出文件生成的产物。"""

    info: AlbumInfo
    pages: list[PageRef]
    pdfs: list[Path]
    failed_images: int
    failed_chapters: int
    work_dir: Path
    archives: list[Path] = field(default_factory=list)
    password: str = ""
    password_source: str = ""


@dataclass(slots=True)
class ForwardCard:
    """一条合并转发消息的内容规划。"""

    header: str
    paths: list[Path]
