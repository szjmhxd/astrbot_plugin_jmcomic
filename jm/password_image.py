"""把密码渲染成图片发送（方便手机端直接查看，不被文本排版拆散）。

不导入 AstrBot；Pillow 在函数内延迟导入。找不到可显示中文的字体时抛错，
由调用方回退成文字发送。
"""

from __future__ import annotations

import os
from pathlib import Path

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
)

_CJK_FONT_MARKERS = (
    "msyh",
    "simhei",
    "simsun",
    "notosanscjk",
    "wqy",
    "pingfang",
    "heiti",
    "sourcehansans",
    "sarasa",
    "droidsansfallback",
)


class PasswordImageError(RuntimeError):
    """无法把密码渲染为图片。"""


def _find_font() -> Path | None:
    env_path = os.environ.get("ASTRBOT_JM_PASSWORD_FONT", "").strip()
    candidates = [Path(env_path)] if env_path else []
    candidates.extend(Path(p) for p in _FONT_CANDIDATES)
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _looks_cjk_capable(path: Path) -> bool:
    name = path.name.lower()
    return any(marker in name for marker in _CJK_FONT_MARKERS)


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for ch in text:
        if ch == "\n":
            lines.append(current)
            current = ""
            continue
        candidate = current + ch
        if current and draw.textlength(candidate, font=font) > max_width:
            lines.append(current)
            current = ch
        else:
            current = candidate
    if current or not lines:
        lines.append(current)
    return lines


def render_password_image(
    password: str,
    out_path: Path,
    *,
    label: str = "加密文件密码",
) -> Path:
    """把密码画成白底黑字的 PNG 图片；返回输出路径。"""
    value = str(password or "")
    if not value:
        raise PasswordImageError("密码为空")
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as exc:
        raise PasswordImageError("缺少依赖 Pillow，无法生成密码图片") from exc

    font_path = _find_font()
    has_non_ascii = any(ord(ch) > 127 for ch in value) or any(ord(ch) > 127 for ch in label)
    if font_path is None:
        if has_non_ascii:
            raise PasswordImageError("系统缺少可显示中文的字体")
        font_label = font_value = None
    else:
        if has_non_ascii and not _looks_cjk_capable(font_path):
            raise PasswordImageError("系统缺少可显示中文的字体")
        try:
            font_label = ImageFont.truetype(str(font_path), 28)
            font_value = ImageFont.truetype(str(font_path), 46)
        except Exception as exc:
            raise PasswordImageError(f"加载字体失败：{type(exc).__name__}") from exc

    if font_value is None:
        font_label = ImageFont.load_default()
        font_value = ImageFont.load_default()

    pad_x, pad_y, gap = 40, 32, 18
    max_text_width = 760
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10), "white"))
    value_lines = _wrap(probe, value, font_value, max_text_width)
    label_width = int(probe.textlength(label, font=font_label))
    line_height_label = 36
    line_height_value = 58
    content_width = max(
        label_width,
        *(int(probe.textlength(line, font=font_value)) for line in value_lines),
    )
    width = max(360, min(900, content_width + pad_x * 2))
    height = pad_y * 2 + line_height_label + gap + line_height_value * len(value_lines)

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    draw.text((pad_x, pad_y), label, font=font_label, fill=(110, 110, 110))
    y = pad_y + line_height_label + gap
    for line in value_lines:
        draw.text((pad_x, y), line, font=font_value, fill=(17, 17, 17))
        y += line_height_value

    out = Path(out_path)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out, format="PNG", optimize=True)
    except Exception as exc:
        raise PasswordImageError(f"保存密码图片失败：{type(exc).__name__}") from exc
    return out
