"""服务层测试：option 映射、下载结果整理、失败清理、异常翻译（用假 jmcomic 替身）。"""

from __future__ import annotations

import base64
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from jm.models import AlbumHandle, AlbumInfo
from jm.service import (
    JmDependencyError,
    JmService,
    JmServiceError,
    JmSettings,
    build_option_dict,
    cleanup_stale_work_dirs,
    collect_pages,
    friendly_error,
)
from tests.stubs import RecordingLogger

# 32x48 的 PNG，足够让 img2pdf 封装（PDF 页面尺寸有最小值限制）
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAwCAIAAAD/zu84AAAARklEQVR4nO3RsQ3AMAwEMTtTp07toTPCuVFHDvACTvv9zpr0jK4vBy74QZIoSZQkShIliZJESaIkUZIoSZQkShIlidJ4oh8vAQHm0RREMgAAAABJRU5ErkJggg=="
)


class FakeImage:
    def __init__(self, index: int) -> None:
        self.index = index


class FakePhoto:
    def __init__(self, index: int, name: str, pages: int = 2) -> None:
        self.index = index
        self.name = name
        self.pages = pages


class FakeAlbum:
    def __init__(self, photos: list[FakePhoto] | None = None) -> None:
        photos = photos if photos is not None else [FakePhoto(1, "第1话", 2)]
        self.album_id = "430371"
        self.name = "测试标题"
        self.authors = ["作者甲"]
        self.page_count = sum(p.pages for p in photos)
        self.episode_list = [1] * max(1, len(photos))
        self.photos = photos


class FakeOption:
    """记录 construct 传入的配置；new_jm_client 返回提供 get_album_detail 的假客户端。"""

    album: FakeAlbum | None = None

    def __init__(self, data: dict, album: FakeAlbum | None = None) -> None:
        self.data = data
        self.album = album

    @classmethod
    def construct(cls, data: dict) -> FakeOption:
        return cls(data, cls.album)

    def new_jm_client(self):
        option = self

        class _Client:
            def get_album_detail(self, aid):
                if option.album is None:
                    raise RuntimeError(f"album {aid} not found")
                return option.album

        return _Client()


class FakeJmcomic:
    def __init__(self, fail_download: bool = False, produce_images: bool = True) -> None:
        self.fail_download = fail_download
        self.produce_images = produce_images

    def new_downloader(self, option: FakeOption):
        jm = self

        class _Downloader:
            def __init__(self) -> None:
                self.download_success_dict: dict = {}
                self.download_failed_image: list = []
                self.download_failed_photo: list = []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def download_by_album_detail(self, album: FakeAlbum) -> None:
                if jm.fail_download:
                    raise RuntimeError("模拟下载失败")
                base = Path(option.data["dir_rule"]["base_dir"])
                success: dict = {}
                if jm.produce_images:
                    for photo in reversed(album.photos):  # 故意乱序，验证会重新排序
                        items = []
                        for page in reversed(range(1, photo.pages + 1)):
                            dst = base / f"chap{photo.index}" / f"{page:03d}.png"
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            dst.write_bytes(TINY_PNG)
                            items.append((str(dst), FakeImage(page)))
                        success[photo] = items
                self.download_success_dict[album] = success

        return _Downloader()


def make_service(tmp: Path, **overrides) -> tuple[JmService, RecordingLogger]:
    settings = JmSettings(**{"build_pdf": True, "pdf_max_mb": 50, **overrides})
    logger = RecordingLogger()
    service = JmService(settings=settings, work_root=tmp / "work", log=logger)
    return service, logger


class BuildOptionDictTest(unittest.TestCase):
    def test_defaults(self):
        data = build_option_dict(JmSettings(), Path("C:/work/job1"))
        self.assertEqual(data["dir_rule"]["base_dir"], str(Path("C:/work/job1")))
        self.assertEqual(data["dir_rule"]["rule"], "Bd_Aid_Pindex_Pname")
        self.assertEqual(data["client"]["impl"], "html")
        self.assertIsNone(data["client"]["postman"]["meta_data"]["proxies"])
        self.assertEqual(data["client"]["domain"], {})
        self.assertTrue(data["download"]["image"]["decode"])
        self.assertIsNone(data["download"]["image"]["suffix"])
        self.assertIs(data["log"], False)

    def test_proxy_and_domains_and_clamps(self):
        settings = JmSettings(
            client_impl="API",
            proxy_url=" http://192.168.1.10:7890 ",
            domain_list=["18comic.vip", " ", "www.cdnaspa.vip"],
            image_threads=99,
            retry_times=0,
        )
        data = build_option_dict(settings, Path("/tmp/x"))
        self.assertEqual(data["client"]["impl"], "api")
        self.assertEqual(
            data["client"]["postman"]["meta_data"]["proxies"],
            {"http": "http://192.168.1.10:7890", "https": "http://192.168.1.10:7890"},
        )
        self.assertEqual(data["client"]["domain"], {"api": ["18comic.vip", "www.cdnaspa.vip"]})
        self.assertEqual(data["download"]["threading"]["image"], 32)
        self.assertEqual(data["client"]["retry_times"], 1)

    def test_unknown_impl_falls_back_to_html(self):
        data = build_option_dict(JmSettings(client_impl="nonsense"), Path("/tmp/x"))
        self.assertEqual(data["client"]["impl"], "html")

    def test_cookies_timeout_photo_threads(self):
        settings = JmSettings(
            cookies=" AVS=abc123; sign=xyz; broken ; =emptykey; empty= ",
            timeout=99,
            photo_threads=99,
        )
        data = build_option_dict(settings, Path("/tmp/x"))
        meta = data["client"]["postman"]["meta_data"]
        self.assertEqual(meta["cookies"], {"AVS": "abc123", "sign": "xyz", "empty": ""})
        self.assertEqual(meta["timeout"], 99)
        self.assertEqual(data["download"]["threading"]["photo"], 16)
        self.assertEqual(data["download"]["threading"]["image"], 8)

    def test_timeout_clamped_and_no_cookies_key_when_empty(self):
        data = build_option_dict(JmSettings(timeout=1), Path("/tmp/x"))
        meta = data["client"]["postman"]["meta_data"]
        self.assertEqual(meta["timeout"], 5)
        self.assertNotIn("cookies", meta)


class CollectPagesTest(unittest.TestCase):
    def test_sorts_and_skips_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            files = {}
            for chapter in (2, 1):
                for page in (2, 1):
                    path = tmp_dir / f"c{chapter}_{page}.jpg"
                    path.write_bytes(b"x")
                    files[(chapter, page)] = str(path)

            p1 = FakePhoto(1, "第一话")
            p2 = FakePhoto(2, "第二话")
            success = {
                p2: [(files[(2, 2)], FakeImage(2)), (files[(2, 1)], FakeImage(1))],
                p1: [
                    (files[(1, 2)], FakeImage(2)),
                    (str(tmp_dir / "missing.jpg"), FakeImage(3)),
                    (files[(1, 1)], FakeImage(1)),
                ],
            }
            pages = collect_pages(success)

            self.assertEqual([p.chapter_index for p in pages], [1, 1, 2, 2])
            self.assertEqual(
                [p.chapter_title for p in pages], ["第一话", "第一话", "第二话", "第二话"]
            )
            self.assertEqual([p.page_index for p in pages], [1, 2, 1, 2])
            self.assertTrue(all(p.page_index >= 1 for p in pages))
            self.assertEqual(pages[0].path.name, "c1_1.jpg")
            self.assertEqual(pages[-1].path.name, "c2_2.jpg")

    def test_empty(self):
        self.assertEqual(collect_pages({}), [])


class FriendlyErrorTest(unittest.TestCase):
    def test_mappings(self):
        missing = _named("MissingAlbumPhotoException", "404")
        self.assertIn("没有找到", friendly_error(missing))
        self.assertIn("代理", friendly_error(_named("ResponseUnexpectedException", "状态码为403")))
        self.assertIn(
            "直连不通",
            friendly_error(_named("RequestRetryAllFailException", "请求重试全部失败: [/setting]")),
        )
        self.assertIn("依赖", friendly_error(JmDependencyError("缺少依赖 jmcomic")))
        self.assertIn("下载失败", friendly_error(JmServiceError("下载失败")))
        self.assertIn("ValueError", friendly_error(ValueError("boom")))


def _named(name: str, message: str) -> BaseException:
    cls = type(name, (Exception,), {})
    return cls(message)


class ServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _patch(self, service: JmService, fake: FakeJmcomic) -> None:
        service._load_jmcomic = lambda: (fake, FakeOption)  # type: ignore[method-assign]

    def test_fetch_album(self):
        FakeOption.album = FakeAlbum()
        service, _ = make_service(self.tmp)
        self._patch(service, FakeJmcomic())
        handle = service.fetch_album("422866")
        self.assertIsInstance(handle, AlbumHandle)
        info = handle.info
        self.assertEqual(info.requested_id, "422866")
        self.assertEqual(info.album_id, "430371")
        self.assertEqual(info.name, "测试标题")
        self.assertEqual(info.authors, ["作者甲"])
        self.assertEqual(info.chapter_count, 1)
        self.assertEqual(info.page_count, 2)

    def test_fetch_album_wraps_error(self):
        FakeOption.album = None
        service, _ = make_service(self.tmp)
        self._patch(service, FakeJmcomic())
        with self.assertRaises(JmServiceError):
            service.fetch_album("1")
        FakeOption.album = FakeAlbum()

    def _handle(self) -> AlbumHandle:
        info = AlbumInfo("422866", "430371", "测试标题", ["作者甲"], 4, 2)
        return AlbumHandle(
            info=info, raw=FakeAlbum([FakePhoto(1, "第一话", 2), FakePhoto(2, "第二话", 2)])
        )

    def test_download_builds_pdf(self):
        service, logger = make_service(self.tmp)
        self._patch(service, FakeJmcomic())
        prepared = service.download(self._handle())

        self.assertEqual(len(prepared.pages), 4)
        self.assertEqual(
            [p.chapter_title for p in prepared.pages], ["第一话", "第一话", "第二话", "第二话"]
        )
        self.assertEqual([p.page_index for p in prepared.pages], [1, 2, 1, 2])
        self.assertEqual(len(prepared.pdfs), 1)
        pdf = prepared.pdfs[0]
        self.assertTrue(pdf.exists())
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
        self.assertIn("JM430371", pdf.name)
        self.assertEqual(prepared.work_dir.parent, self.tmp / "work")
        self.assertTrue(logger.texts("info"))

    def test_download_archive_and_encryption(self):
        try:
            import cryptography  # noqa: F401
            import pyzipper
            from pypdf import PdfReader
        except ImportError as exc:
            self.skipTest(f"依赖缺失：{exc}")
        service, logger = make_service(
            self.tmp,
            build_pdf=True,
            build_archive=True,
            encrypt_pdf=True,
            encrypt_archive=True,
            encrypt_names=True,
            password_source="固定密码",
            fixed_password="abc12345",
        )
        self._patch(service, FakeJmcomic())
        prepared = service.download(self._handle())

        self.assertEqual(prepared.password, "abc12345")
        self.assertEqual(prepared.password_source, "固定密码")
        self.assertEqual(len(prepared.pdfs), 1)
        self.assertEqual(len(prepared.archives), 1)
        pdf = prepared.pdfs[0]
        archive_path = prepared.archives[0]
        self.assertRegex(pdf.stem, r"^[0-9a-f]{16}$")
        self.assertRegex(archive_path.stem, r"^[0-9a-f]{16}$")
        self.assertNotIn("430371", pdf.name)
        self.assertNotIn("测试标题", archive_path.name)

        reader = PdfReader(str(pdf))
        self.assertTrue(reader.is_encrypted)
        self.assertTrue(reader.decrypt("abc12345"))
        self.assertEqual(len(reader.pages), 4)
        with pyzipper.AESZipFile(archive_path) as archive:
            archive.setpassword(b"abc12345")
            self.assertEqual(len(archive.namelist()), 4)
        self.assertFalse(any("abc12345" in t for t in logger.texts()))

    def test_download_without_pdf(self):
        service, _ = make_service(self.tmp, build_pdf=False)
        self._patch(service, FakeJmcomic())
        prepared = service.download(self._handle())
        self.assertEqual(prepared.pdfs, [])
        self.assertEqual(len(prepared.pages), 4)

    def test_download_failure_cleans_workdir(self):
        service, _ = make_service(self.tmp)
        self._patch(service, FakeJmcomic(fail_download=True))
        with self.assertRaises(RuntimeError):
            service.download(self._handle())
        work_root = self.tmp / "work"
        leftovers = list(work_root.iterdir()) if work_root.exists() else []
        self.assertEqual(leftovers, [])

    def test_download_failure_keeps_files_when_configured(self):
        service, _ = make_service(self.tmp, keep_files=True)
        self._patch(service, FakeJmcomic(fail_download=True))
        with self.assertRaises(RuntimeError):
            service.download(self._handle())
        self.assertTrue(any((self.tmp / "work").glob("*")))

    def test_download_with_no_images_raises(self):
        service, _ = make_service(self.tmp)
        self._patch(service, FakeJmcomic(produce_images=False))
        with self.assertRaises(JmServiceError):
            service.download(self._handle())
        work_root = self.tmp / "work"
        self.assertEqual(list(work_root.iterdir()) if work_root.exists() else [], [])


class CleanupStaleWorkDirsTest(unittest.TestCase):
    def test_removes_only_old_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "old_job"
            old.mkdir()
            (old / "a.txt").write_text("x", encoding="utf-8")
            new = root / "new_job"
            new.mkdir()
            loose = root / "notes.txt"
            loose.write_text("keep", encoding="utf-8")
            past = time.time() - 48 * 3600
            import os

            os.utime(old, (past, past))

            removed = cleanup_stale_work_dirs(root, 24)
            self.assertEqual(removed, 1)
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
            self.assertTrue(loose.exists())

    def test_disabled_and_missing_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(cleanup_stale_work_dirs(root / "not_exist", 24), 0)
            self.assertEqual(cleanup_stale_work_dirs(root, 0), 0)
            self.assertEqual(cleanup_stale_work_dirs(root, "bad"), 0)  # type: ignore[arg-type]

    def test_logs_when_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "old_job"
            old.mkdir()
            past = time.time() - 48 * 3600
            import os

            os.utime(old, (past, past))
            logger = RecordingLogger()
            self.assertEqual(cleanup_stale_work_dirs(root, 24, logger), 1)
            self.assertTrue(logger.texts("info"))


if __name__ == "__main__":
    unittest.main()
