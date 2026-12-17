"""PDF 生成与自动拆卷测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from jm.pdf import (
    JPEG_QUALITY_LADDER,
    PdfBuildError,
    build_pdfs,
    build_pdfs_adaptive,
    render_pdf,
    render_pdf_jpeg,
    validate_pdf,
)


class FakeJpegRenderer:
    """按质量档位写固定体积的假 JPEG 渲染器（默认写合法 PDF 头部无关）。"""

    def __init__(self, per_page: dict[int, int]) -> None:
        self.per_page = per_page
        self.calls: list[tuple[int, int, Path]] = []

    def __call__(self, paths, out_path: Path, quality: int) -> None:
        self.calls.append((len(paths), quality, out_path))
        out_path.write_bytes(b"J" * (self.per_page[quality] * len(paths)))


class FakeRenderer:
    """每页按固定字节数写假 PDF，用来验证拆卷逻辑而不依赖 img2pdf。"""

    def __init__(self, bytes_per_page: int = 100) -> None:
        self.bytes_per_page = bytes_per_page
        self.calls: list[tuple[int, Path]] = []

    def __call__(self, paths, out_path: Path) -> None:
        self.calls.append((len(paths), out_path))
        out_path.write_bytes(b"P" * (self.bytes_per_page * len(paths)))


class BuildPdfsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.out_dir = Path(self._tmp.name)
        self.pages = [Path(f"page_{i:03d}.jpg") for i in range(1, 5)]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_single_volume_renamed_to_stem(self):
        renderer = FakeRenderer()
        pdfs = build_pdfs(self.pages, self.out_dir, "标题", max_bytes=1000, renderer=renderer)
        self.assertEqual(pdfs, [self.out_dir / "标题.pdf"])
        self.assertEqual(len(pdfs[0].read_bytes()), 400)

    def test_no_limit_disables_split(self):
        renderer = FakeRenderer()
        pdfs = build_pdfs(self.pages, self.out_dir, "T", max_bytes=0, renderer=renderer)
        self.assertEqual(len(pdfs), 1)
        self.assertEqual(len(renderer.calls), 1)

    def test_exact_limit_not_split(self):
        renderer = FakeRenderer(bytes_per_page=100)
        pdfs = build_pdfs(self.pages, self.out_dir, "T", max_bytes=400, renderer=renderer)
        self.assertEqual(len(pdfs), 1)

    def test_oversize_splits_in_halves(self):
        renderer = FakeRenderer(bytes_per_page=100)
        pdfs = build_pdfs(self.pages, self.out_dir, "T", max_bytes=250, renderer=renderer)
        self.assertEqual(
            [p.name for p in pdfs],
            ["T_001-002.pdf", "T_003-004.pdf"],
        )
        self.assertTrue(all(p.stat().st_size == 200 for p in pdfs))
        # 第一次整本渲染超限后删掉了，不应留下 T_001-004.pdf
        self.assertFalse((self.out_dir / "T_001-004.pdf").exists())

    def test_single_oversize_page_kept(self):
        renderer = FakeRenderer(bytes_per_page=500)
        pdfs = build_pdfs([self.pages[0]], self.out_dir, "T", max_bytes=100, renderer=renderer)
        self.assertEqual(len(pdfs), 1)
        self.assertEqual(pdfs[0].stat().st_size, 500)

    def test_empty_returns_empty(self):
        self.assertEqual(build_pdfs([], self.out_dir, "T", renderer=FakeRenderer()), [])


class AdaptivePdfTest(unittest.TestCase):
    """超限时先自动轻微压缩（选能装下的最高质量），装不下才拆卷。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.out_dir = Path(self._tmp.name)
        self.pages = [Path(f"page_{i:03d}.jpg") for i in range(1, 5)]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_fits_lossless_no_compression(self):
        lossless = FakeRenderer(bytes_per_page=100)
        jpeg = FakeJpegRenderer({q: 10 for q in JPEG_QUALITY_LADDER})
        pdfs = build_pdfs_adaptive(
            self.pages,
            self.out_dir,
            "T",
            max_bytes=400,
            renderer=lossless,
            jpeg_renderer=jpeg,
        )
        self.assertEqual(pdfs, [self.out_dir / "T.pdf"])
        self.assertEqual(jpeg.calls, [])

    def test_picks_highest_quality_that_fits(self):
        lossless = FakeRenderer(bytes_per_page=100)  # 4 页无损 400
        jpeg = FakeJpegRenderer({95: 80, 85: 45, 75: 20})
        pdfs = build_pdfs_adaptive(
            self.pages,
            self.out_dir,
            "T",
            max_bytes=200,
            renderer=lossless,
            jpeg_renderer=jpeg,
            quality_ladder=(95, 85, 75),
        )
        self.assertEqual([p.name for p in pdfs], ["T.pdf"])
        self.assertEqual(pdfs[0].stat().st_size, 180)  # 85 档：45*4，正好装下
        self.assertEqual(jpeg.calls[-1][1], 85)
        self.assertFalse((self.out_dir / ".T_001-004.pdf.try").exists())

    def test_no_quality_fits_splits_and_recompresses_halves(self):
        lossless = FakeRenderer(bytes_per_page=100)  # 整本 400，半本 200
        jpeg = FakeJpegRenderer({95: 60, 75: 60})  # 整本 240 装不下，半本 120 可装
        pdfs = build_pdfs_adaptive(
            self.pages,
            self.out_dir,
            "T",
            max_bytes=150,
            renderer=lossless,
            jpeg_renderer=jpeg,
            quality_ladder=(95, 75),
        )
        self.assertEqual([p.name for p in pdfs], ["T_001-002.pdf", "T_003-004.pdf"])
        self.assertTrue(all(p.stat().st_size == 120 for p in pdfs))
        self.assertTrue(any(call[1] == 95 and call[0] == 2 for call in jpeg.calls))

    def test_single_oversized_page_stays_lossless(self):
        lossless = FakeRenderer(bytes_per_page=500)
        jpeg = FakeJpegRenderer({95: 180, 75: 150})
        pdfs = build_pdfs_adaptive(
            [self.pages[0]],
            self.out_dir,
            "T",
            max_bytes=100,
            renderer=lossless,
            jpeg_renderer=jpeg,
            quality_ladder=(95, 75),
        )
        self.assertEqual(pdfs, [self.out_dir / "T.pdf"])
        self.assertEqual(pdfs[0].stat().st_size, 500)

    def test_logs_compression_choice(self):
        class Log:
            def __init__(self):
                self.items: list[str] = []

            def info(self, message, *args):
                self.items.append(message % args if args else message)

        lossless = FakeRenderer(bytes_per_page=100)
        jpeg = FakeJpegRenderer({95: 80, 85: 45, 75: 20})
        log = Log()
        build_pdfs_adaptive(
            self.pages,
            self.out_dir,
            "T",
            max_bytes=200,
            renderer=lossless,
            jpeg_renderer=jpeg,
            quality_ladder=(95, 85, 75),
            log=log,
        )
        self.assertTrue(any("已自动压缩为 JPEG 质量 85" in item for item in log.items))


class ValidatePdfTest(unittest.TestCase):
    def test_accepts_valid_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "ok.pdf"
            good.write_bytes(b"%PDF-1.5\n" + b"0" * 2000)
            validate_pdf(good)

    def test_rejects_bad_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            small = tmp_dir / "small.pdf"
            small.write_bytes(b"%PDF-1.5")
            with self.assertRaises(PdfBuildError):
                validate_pdf(small)

            wrong = tmp_dir / "wrong.pdf"
            wrong.write_bytes(b"<html>" + b"x" * 2000)
            with self.assertRaises(PdfBuildError):
                validate_pdf(wrong)

            with self.assertRaises(PdfBuildError):
                validate_pdf(tmp_dir / "missing.pdf")


class RealPdfTest(unittest.TestCase):
    """用真实 Pillow + img2pdf 验证常见图片格式可被封进 PDF。"""

    def test_render_common_formats(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow 未安装")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images: list[Path] = []
            specs = [
                ("a.jpg", "RGB", "JPEG"),
                ("b.png", "RGBA", "PNG"),
                ("c.webp", "RGB", "WEBP"),
                ("d.gif", "P", "GIF"),
            ]
            for name, mode, fmt in specs:
                path = tmp_dir / name
                Image.new(mode, (40, 60)).save(path, fmt)
                images.append(path)

            try:
                pdfs = build_pdfs(images, tmp_dir, "real", max_bytes=0)
            except PdfBuildError as exc:  # 环境缺 img2pdf
                self.skipTest(str(exc))

            self.assertEqual(len(pdfs), 1)
            data = pdfs[0].read_bytes()
            self.assertTrue(data.startswith(b"%PDF"))
            self.assertGreater(len(data), 500)

    def test_render_pdf_jpeg_real(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow 未安装")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images: list[Path] = []
            for index in range(2):
                path = tmp_dir / f"{index}.png"
                Image.new("RGB", (120, 160), (index * 80, 60, 120)).save(path, "PNG")
                images.append(path)
            out = tmp_dir / "jpeg.pdf"
            try:
                render_pdf_jpeg(images, out, 85)
            except PdfBuildError as exc:
                self.skipTest(str(exc))
            data = out.read_bytes()
            self.assertTrue(data.startswith(b"%PDF"))
            validate_pdf(out)

    def test_broken_image_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            broken = tmp_dir / "broken.jpg"
            broken.write_bytes(b"not an image")
            with self.assertRaises(PdfBuildError):
                render_pdf([broken], tmp_dir / "out.pdf")


if __name__ == "__main__":
    unittest.main()
