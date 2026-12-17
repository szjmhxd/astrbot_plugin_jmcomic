"""合并转发缩略图：控制 base64 内联体积，同时不破坏原图与长条图。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import random

from PIL import Image

from jm.forward import prepare_card_images
from jm.models import PageRef


def _page(path: Path, index: int) -> PageRef:
    return PageRef(path=path, chapter_index=1, chapter_title="第1话", page_index=index)


class PrepareCardImagesTest(unittest.TestCase):
    def test_resize_wide_image_to_jpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "a.png"
            Image.new("RGB", (2160, 3000), (200, 60, 60)).save(src, "PNG")
            pages = [_page(src, 1)]
            out = prepare_card_images(pages, root / "out", max_width=1080, quality=80)
            self.assertEqual(len(out), 1)
            target = out[0]
            self.assertTrue(target.is_file())
            self.assertEqual(target.suffix, ".jpg")
            with Image.open(target) as image:
                self.assertEqual(image.width, 1080)
                self.assertEqual(image.height, 1500)
            # 原图保持不动
            with Image.open(src) as original:
                self.assertEqual(original.size, (2160, 3000))

    def test_tall_strip_keeps_width(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "strip.png"
            Image.new("RGB", (800, 6000), (30, 30, 200)).save(src, "PNG")
            out = prepare_card_images([_page(src, 1)], root / "out", max_width=1080)
            with Image.open(out[0]) as image:
                self.assertEqual(image.size, (800, 6000))

    def test_rgba_converted_with_white_background(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "alpha.png"
            # 用带噪点的 RGBA 图确保 PNG 较大、压成的 JPEG 确实更小
            rng = random.Random(7)
            pixels = [
                (rng.randrange(256), rng.randrange(256), rng.randrange(256), 0)
                for _ in range(300 * 400)
            ]
            image = Image.new("RGBA", (300, 400))
            image.putdata(pixels)
            image.save(src, "PNG")
            out = prepare_card_images([_page(src, 1)], root / "out")
            self.assertEqual(out[0].suffix, ".jpg")
            with Image.open(out[0]) as result:
                self.assertEqual(result.mode, "RGB")
                self.assertEqual(result.getpixel((10, 10)), (255, 255, 255))

    def test_never_returns_larger_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "tiny.jpg"
            Image.new("RGB", (16, 16), (10, 10, 10)).save(src, "JPEG", quality=30)
            out = prepare_card_images([_page(src, 1)], root / "out")
            self.assertTrue(out[0].is_file())
            if out[0] != src:
                self.assertLess(out[0].stat().st_size, src.stat().st_size)

    def test_bad_image_falls_back_to_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "broken.jpg"
            src.write_bytes(b"not an image")
            out = prepare_card_images([_page(src, 1)], root / "out")
            self.assertEqual(out, [src])

    def test_order_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rng = random.Random(11)
            paths = []
            for i in range(1, 4):
                p = root / f"{i}.png"
                image = Image.new("RGB", (1600, 1200))
                image.putdata(
                    [
                        (rng.randrange(256), rng.randrange(256), rng.randrange(256))
                        for _ in range(1600 * 1200)
                    ]
                )
                image.save(p, "PNG")
                paths.append(p)
            out = prepare_card_images([_page(p, i) for i, p in enumerate(paths, 1)], root / "out")
            self.assertEqual([p.name for p in out], ["0001.jpg", "0002.jpg", "0003.jpg"])


if __name__ == "__main__":
    unittest.main()
