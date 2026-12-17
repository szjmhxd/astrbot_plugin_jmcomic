"""合并转发卡片用的缩略图：控制 base64 内联后的消息体积。

AstrBot 的 ``Node.to_dict`` 会把节点里的本地图片整张读出来 base64 内联，
原图（PNG / 大尺寸 JPEG）直接塞进合并转发很容易让单条消息过大、QQ 不返回回执。
这里在发送前把卡片图统一转成宽度不超过 1080 的 JPEG，PDF 仍使用原图。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from .models import PageRef

CARD_IMAGE_MAX_WIDTH = 1080
CARD_IMAGE_QUALITY = 80


def prepare_card_images(
    pages: Sequence[PageRef],
    out_dir: Path,
    max_width: int = CARD_IMAGE_MAX_WIDTH,
    quality: int = CARD_IMAGE_QUALITY,
) -> list[Path]:
    """为每一页生成合并转发用的 JPEG 缩略图，按原顺序返回路径。

    处理失败或压完反而更大的情况回退到原图，保证不影响发送流程。
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    width_limit = max(320, int(max_width))
    q = max(40, min(int(quality), 95))

    from PIL import Image

    results: list[Path] = []
    for index, page in enumerate(pages, 1):
        source = Path(page.path)
        try:
            with Image.open(source) as image:
                # 动图只取第一帧，避免转换失败
                try:
                    image.seek(0)
                except Exception:
                    pass
                if image.mode in ("RGBA", "LA") or (
                    image.mode == "P" and "transparency" in image.info
                ):
                    rgba = image.convert("RGBA")
                    canvas = Image.new("RGB", rgba.size, (255, 255, 255))
                    canvas.paste(rgba, mask=rgba.split()[-1])
                    rgb = canvas
                else:
                    rgb = image.convert("RGB")
                width, height = rgb.size
                if width > width_limit:
                    new_height = max(1, round(height * width_limit / width))
                    rgb = rgb.resize((width_limit, new_height), Image.LANCZOS)
                target = out_dir / f"{index:04d}.jpg"
                rgb.save(target, "JPEG", quality=q, optimize=True)
                if target.stat().st_size >= source.stat().st_size:
                    target.unlink(missing_ok=True)
                    results.append(source)
                else:
                    results.append(target)
        except Exception:
            results.append(source)
    return results
