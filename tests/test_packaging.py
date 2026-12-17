"""加密、压缩包与输出编排测试（真实 Pillow / img2pdf / pypdf / pyzipper / py7zr）。"""

from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_PARENT = PLUGIN_ROOT.parent
for path in (PLUGIN_ROOT, PACKAGE_PARENT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from astrbot_plugin_jmcomic.jm.archives import (
    ArchiveError,
    build_archives,
    normalize_format,
    validate_archive,
    write_archive,
)
from astrbot_plugin_jmcomic.jm.models import PageRef
from astrbot_plugin_jmcomic.jm.packaging import (
    MAX_PART_BYTES,
    OutputSettings,
    effective_part_bytes,
    produce_outputs,
)
from astrbot_plugin_jmcomic.jm.pdf import PdfBuildError, build_pdfs, protect_pdf, validate_pdf

from tests.stubs import RecordingLogger


def _make_images(tmp_dir: Path, count: int = 2) -> list[Path]:
    from PIL import Image, ImageDraw

    paths: list[Path] = []
    for index in range(count):
        path = tmp_dir / f"src_{index + 1:02d}.png"
        image = Image.new("RGB", (120, 160), (250, 245, 235))
        draw = ImageDraw.Draw(image)
        draw.rectangle((10, 10, 110, 150), outline=(index * 40 % 255, 80, 120), width=3)
        draw.text((20, 20), f"page {index + 1}", fill=(0, 0, 0))
        image.save(path, "PNG")
        paths.append(path)
    return paths


def _make_pages(tmp_dir: Path, count: int = 2) -> list[PageRef]:
    return [
        PageRef(path=path, chapter_index=1, chapter_title="第一话", page_index=i + 1)
        for i, path in enumerate(_make_images(tmp_dir, count))
    ]


class FakeArchiveRenderer:
    def __init__(self, bytes_per_page: int = 300) -> None:
        self.bytes_per_page = bytes_per_page
        self.calls: list[tuple[int, Path]] = []

    def __call__(self, paths, out_path: Path) -> None:
        self.calls.append((len(paths), out_path))
        out_path.write_bytes(b"Z" * (self.bytes_per_page * len(paths)))


class PdfProtectTest(unittest.TestCase):
    def _make_pdf(self, tmp_dir: Path) -> Path:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        images = _make_images(tmp_dir, 2)
        try:
            pdfs = build_pdfs(images, tmp_dir / "pdf", "测试标题", max_bytes=0)
        except PdfBuildError as exc:
            self.skipTest(str(exc))
        return pdfs[0]

    def _reader(self):
        try:
            from pypdf import PdfReader
        except ImportError:
            self.skipTest("pypdf 未安装")
        return PdfReader

    def test_encrypt_ascii_and_chinese_password(self):
        PdfReader = self._reader()
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography 未安装")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            for password in ("Abc123!@#", "中文密码2026"):
                with self.subTest(password=password):
                    pdf = self._make_pdf(tmp_dir / f"sub_{abs(hash(password))}")
                    protect_pdf(pdf, password, clear_metadata=True)
                    validate_pdf(pdf)
                    reader = PdfReader(str(pdf))
                    self.assertTrue(reader.is_encrypted)
                    self.assertEqual(reader.decrypt("wrong-password"), 0)
                    self.assertTrue(reader.decrypt(password))
                    self.assertEqual(len(reader.pages), 2)
                    self.assertIsNone(reader.metadata)

    def test_empty_password_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pdf = self._make_pdf(tmp_dir)
            with self.assertRaises(PdfBuildError):
                protect_pdf(pdf, "")


class ArchiveTest(unittest.TestCase):
    def test_plain_zip_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = _make_images(tmp_dir, 2)
            out = tmp_dir / "plain.zip"
            write_archive(images, out, "zip")
            validate_archive(out, "zip")
            with zipfile.ZipFile(out) as archive:
                self.assertEqual(archive.namelist(), ["0001.png", "0002.png"])
                self.assertEqual(archive.read("0001.png"), images[0].read_bytes())
                self.assertEqual(archive.read("0002.png"), images[1].read_bytes())

    def test_encrypted_zip_aes(self):
        try:
            import pyzipper
        except ImportError:
            self.skipTest("pyzipper 未安装")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = _make_images(tmp_dir, 2)
            out = tmp_dir / "secret.zip"
            password = "中文密码@123"
            write_archive(images, out, "zip", password=password)
            validate_archive(out, "zip")
            with pyzipper.AESZipFile(out) as archive:
                self.assertEqual(archive.namelist(), ["0001.png", "0002.png"])
                archive.setpassword(password.encode("utf-8"))
                self.assertEqual(archive.read("0001.png"), images[0].read_bytes())
            with pyzipper.AESZipFile(out) as archive:
                archive.setpassword(b"wrong-password")
                with self.assertRaises(RuntimeError):
                    archive.read("0001.png")

    def test_7z_encrypted_names(self):
        try:
            import py7zr
            from py7zr.exceptions import PasswordRequired
        except ImportError:
            self.skipTest("py7zr 未安装")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = _make_images(tmp_dir, 2)
            out = tmp_dir / "secret.7z"
            password = "中文密码@123"
            write_archive(images, out, "7z", password=password, encrypt_names=True)
            validate_archive(out, "7z")
            with (
                self.assertRaises(PasswordRequired),
                py7zr.SevenZipFile(out, "r") as archive,
            ):
                archive.getnames()
            with py7zr.SevenZipFile(out, "r", password=password) as archive:
                self.assertEqual(archive.getnames(), ["0001.png", "0002.png"])
            extract_dir = tmp_dir / "extracted"
            with py7zr.SevenZipFile(out, "r", password=password) as archive:
                archive.extractall(extract_dir)
            self.assertEqual((extract_dir / "0001.png").read_bytes(), images[0].read_bytes())

    def test_7z_without_name_encryption(self):
        try:
            import py7zr
        except ImportError:
            self.skipTest("py7zr 未安装")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = _make_images(tmp_dir, 1)
            out = tmp_dir / "content_only.7z"
            write_archive(images, out, "7zip", password="pw123456", encrypt_names=False)
            validate_archive(out, "7z")
            with py7zr.SevenZipFile(out, "r") as archive:
                self.assertEqual(archive.getnames(), ["0001.png"])

    def test_validate_rejects_bad_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            missing = tmp_dir / "missing.zip"
            with self.assertRaises(ArchiveError):
                validate_archive(missing)
            tiny = tmp_dir / "tiny.zip"
            tiny.write_bytes(b"PK")
            with self.assertRaises(ArchiveError):
                validate_archive(tiny)
            wrong = tmp_dir / "wrong.zip"
            wrong.write_bytes(b"<html>" + b"x" * 100)
            with self.assertRaises(ArchiveError):
                validate_archive(wrong)
            wrong_7z = tmp_dir / "wrong.7z"
            wrong_7z.write_bytes(b"PK\x03\x04" + b"x" * 100)
            with self.assertRaises(ArchiveError):
                validate_archive(wrong_7z, "7z")

    def test_empty_images_raises(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ArchiveError):
            write_archive([], Path(tmp) / "empty.zip", "zip")

    def test_format_normalization(self):
        self.assertEqual(normalize_format("7Z"), "7z")
        self.assertEqual(normalize_format("7zip"), "7z")
        self.assertEqual(normalize_format("nonsense"), "zip")
        self.assertEqual(normalize_format(""), "zip")

    def test_build_archives_splits_by_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = _make_images(tmp_dir, 4)
            renderer = FakeArchiveRenderer(bytes_per_page=500)
            out_dir = tmp_dir / "out"
            parts = build_archives(images, out_dir, "T", "zip", max_bytes=1200, renderer=renderer)
            self.assertEqual([p.name for p in parts], ["T_001-002.zip", "T_003-004.zip"])
            self.assertEqual([c[0] for c in renderer.calls], [4, 2, 2])
            self.assertTrue(all(p.stat().st_size == 1000 for p in parts))

    def test_build_archives_single_oversized_page_and_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            images = _make_images(tmp_dir, 1)
            renderer = FakeArchiveRenderer(bytes_per_page=500)
            parts = build_archives(images, tmp_dir, "T", "7z", max_bytes=100, renderer=renderer)
            self.assertEqual([p.name for p in parts], ["T.7z"])
            self.assertEqual(
                build_archives([], tmp_dir, "T", "zip", renderer=renderer),
                [],
            )


class EffectivePartBytesTest(unittest.TestCase):
    """单卷上限一律钳制到 40 MB 目标，旧配置里的 48/50/0 都按 40 MB 生效。"""

    def test_default_and_normal_values(self):
        self.assertEqual(MAX_PART_BYTES, 40 * 1024 * 1024)
        self.assertEqual(effective_part_bytes(40), 40 * 1024 * 1024)
        self.assertEqual(effective_part_bytes(15), 15 * 1024 * 1024)
        self.assertEqual(effective_part_bytes("30"), 30 * 1024 * 1024)

    def test_oversize_and_zero_clamped_to_part_cap(self):
        self.assertEqual(effective_part_bytes(48), MAX_PART_BYTES)
        self.assertEqual(effective_part_bytes(50), MAX_PART_BYTES)
        self.assertEqual(effective_part_bytes(2048), MAX_PART_BYTES)
        self.assertEqual(effective_part_bytes(0), MAX_PART_BYTES)
        self.assertEqual(effective_part_bytes(-3), MAX_PART_BYTES)

    def test_invalid_falls_back_to_default(self):
        self.assertEqual(effective_part_bytes("bad"), 40 * 1024 * 1024)
        self.assertEqual(effective_part_bytes(None, 25), 25 * 1024 * 1024)


class ProduceOutputsTest(unittest.TestCase):
    def test_default_outputs_preserve_names_and_no_password(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pages = _make_pages(tmp_dir, 3)
            logger = RecordingLogger()
            bundle = produce_outputs(
                pages,
                tmp_dir / "work",
                "JM430371 测试标题",
                OutputSettings(build_pdf=True, build_archive=True, archive_format="zip"),
                logger,
            )
            self.assertEqual(len(bundle.pdfs), 1)
            self.assertEqual(len(bundle.archives), 1)
            self.assertEqual(bundle.pdfs[0].name, "JM430371 测试标题.pdf")
            self.assertEqual(bundle.archives[0].name, "JM430371 测试标题.zip")
            self.assertEqual(bundle.password, "")
            validate_pdf(bundle.pdfs[0])
            validate_archive(bundle.archives[0], "zip")
            with zipfile.ZipFile(bundle.archives[0]) as archive:
                self.assertEqual(archive.namelist(), ["0001.png", "0002.png", "0003.png"])

    def test_encrypted_outputs_with_obfuscated_names(self):
        try:
            import cryptography  # noqa: F401
            import pyzipper
            from pypdf import PdfReader
        except ImportError as exc:
            self.skipTest(f"依赖缺失：{exc}")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pages = _make_pages(tmp_dir, 2)
            logger = RecordingLogger()
            settings = OutputSettings(
                build_pdf=True,
                build_archive=True,
                encrypt_pdf=True,
                encrypt_archive=True,
                encrypt_names=True,
                password_source="随机生成",
                random_length=12,
                random_chinese=False,
            )
            bundle = produce_outputs(pages, tmp_dir / "work", "秘密标题", settings, logger)
            password = bundle.password
            self.assertEqual(len(password), 12)
            self.assertEqual(bundle.password_source, "随机生成")
            self.assertFalse(any(password in t for t in logger.texts()))

            pdf = bundle.pdfs[0]
            archive_path = bundle.archives[0]
            self.assertNotIn("秘密标题", pdf.name)
            self.assertRegex(pdf.stem, r"^[0-9a-f]{16}$")
            self.assertNotIn("秘密标题", archive_path.name)
            self.assertRegex(archive_path.stem, r"^[0-9a-f]{16}$")

            reader = PdfReader(str(pdf))
            self.assertTrue(reader.is_encrypted)
            self.assertTrue(reader.decrypt(password))
            self.assertEqual(len(reader.pages), 2)

            with pyzipper.AESZipFile(archive_path) as archive:
                archive.setpassword(password.encode("utf-8"))
                self.assertEqual(len(archive.namelist()), 2)

    def test_fixed_password_for_pdf(self):
        try:
            import cryptography  # noqa: F401
            from pypdf import PdfReader
        except ImportError as exc:
            self.skipTest(f"依赖缺失：{exc}")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pages = _make_pages(tmp_dir, 2)
            settings = OutputSettings(
                build_pdf=True,
                encrypt_pdf=True,
                password_source="固定密码",
                fixed_password="my-pass-2026",
            )
            bundle = produce_outputs(pages, tmp_dir / "work", "标题", settings)
            self.assertEqual(bundle.password, "my-pass-2026")
            self.assertEqual(bundle.password_source, "固定密码")
            self.assertIn("标题", bundle.pdfs[0].name)
            reader = PdfReader(str(bundle.pdfs[0]))
            self.assertTrue(reader.decrypt("my-pass-2026"))

    def test_date_password_with_7z_header_encryption(self):
        try:
            import cryptography  # noqa: F401
            import py7zr
            from py7zr.exceptions import PasswordRequired
            from pypdf import PdfReader
        except ImportError as exc:
            self.skipTest(f"依赖缺失：{exc}")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pages = _make_pages(tmp_dir, 2)
            settings = OutputSettings(
                build_pdf=True,
                build_archive=True,
                archive_format="7z",
                encrypt_pdf=True,
                encrypt_archive=True,
                encrypt_names=True,
                password_source="当天日期星期",
                date_password_format="{date}{weekday}",
            )
            bundle = produce_outputs(
                pages,
                tmp_dir / "work",
                "标题",
                settings,
                now=datetime(2026, 12, 18, 8, 30),
            )
            self.assertEqual(bundle.password, "20261218星期五")
            self.assertEqual(bundle.password_source, "当天日期星期")
            self.assertRegex(bundle.pdfs[0].stem, r"^[0-9a-f]{16}$")
            self.assertRegex(bundle.archives[0].stem, r"^[0-9a-f]{16}$")
            self.assertEqual(bundle.archives[0].suffix, ".7z")
            reader = PdfReader(str(bundle.pdfs[0]))
            self.assertTrue(reader.decrypt("20261218星期五"))
            with (
                self.assertRaises(PasswordRequired),
                py7zr.SevenZipFile(bundle.archives[0], "r") as archive,
            ):
                archive.getnames()
            with py7zr.SevenZipFile(bundle.archives[0], "r", password="20261218星期五") as archive:
                self.assertEqual(len(archive.getnames()), 2)

    def test_sentence_api_password_for_archive(self):
        try:
            import pyzipper
        except ImportError:
            self.skipTest("pyzipper 未安装")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pages = _make_pages(tmp_dir, 2)
            settings = OutputSettings(
                build_pdf=False,
                build_archive=True,
                encrypt_archive=True,
                password_source="开放 API 句子",
                sentence_max_length=6,
            )
            bundle = produce_outputs(
                pages,
                tmp_dir / "work",
                "标题",
                settings,
                fetcher=lambda url, timeout: '{"hitokoto": "海内存知己，天涯若比邻。"}',
            )
            self.assertEqual(bundle.pdfs, [])
            self.assertEqual(bundle.password, "海内存知己天")
            self.assertEqual(bundle.password_source, "开放 API 句子")
            with pyzipper.AESZipFile(bundle.archives[0]) as archive:
                archive.setpassword(bundle.password.encode("utf-8"))
                self.assertEqual(len(archive.namelist()), 2)

    def test_only_images_produces_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pages = _make_pages(tmp_dir, 1)
            bundle = produce_outputs(
                pages,
                tmp_dir / "work",
                "标题",
                OutputSettings(build_pdf=False, build_archive=False, encrypt_pdf=True),
            )
            self.assertEqual(bundle.pdfs, [])
            self.assertEqual(bundle.archives, [])
            self.assertEqual(bundle.password, "")


if __name__ == "__main__":
    unittest.main()
