"""哔咔（Picacomic）签名、解析、登录态与服务层测试（用假客户端替身，不联网）。"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_PARENT = PLUGIN_ROOT.parent
if str(PACKAGE_PARENT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_PARENT))

# pica 通过相对导入引用同级 jm 包，必须按插件包（而非顶层目录）导入
from astrbot_plugin_jmcomic.jm.models import AlbumInfo
from astrbot_plugin_jmcomic.pica.auth import PicaAuth, clear_token_cache, parse_token_expire
from astrbot_plugin_jmcomic.pica.client import PicaAuthError, PicaError, build_headers, sign_request
from astrbot_plugin_jmcomic.pica.service import PicaService, PicaSettings, friendly_pica_error
from astrbot_plugin_jmcomic.pica.utils import (
    build_image_url,
    format_pica_search,
    format_pica_summary,
    is_pica_id,
    parse_pica_target,
    pick_image_paths,
)

from tests.stubs import QUIET_LOGGER, RecordingLogger

# 32x48 的 PNG，足够让 img2pdf 封装
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAwCAIAAAD/zu84AAAARklEQVR4nO3RsQ3AMAwEMTtTp07toTPCuVFHDvACTvv9zpr0jK4vBy74QZIoSZQkShIliZJESaIkUZIoSZQkShIlidJ4oh8vAQHm0RREMgAAAABJRU5ErkJggg=="
)
COMIC_ID = "5c4a17b19b7955ef19b0f7f5"


def make_jwt(exp: float) -> str:
    def enc(obj: dict) -> str:
        raw = json.dumps(obj).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    return f"{enc({'alg': 'HS256'})}.{enc({'exp': exp})}.sig"


class FakePicaClient:
    """记录调用并返回内存数据的假哔咔客户端。"""

    def __init__(self, fail_url_part: str = "") -> None:
        self.login_calls = 0
        self.downloaded: list[str] = []
        self.search_calls: list[tuple[str, int]] = []
        self.fail_url_part = fail_url_part

    def login(self, email: str, password: str) -> str:
        self.login_calls += 1
        return make_jwt(time.time() + 3600)

    def search(self, keyword: str, page: int = 1, token: str | None = None) -> dict:
        self.search_calls.append((keyword, page))
        return {
            "docs": [
                {
                    "_id": COMIC_ID,
                    "title": "测试作品标题",
                    "author": "作者甲",
                    "totalLikes": 321,
                }
            ],
            "total": 17,
        }

    def comic_info(self, comic_id: str, token: str | None = None) -> dict:
        if comic_id != COMIC_ID:
            return {}
        return {
            "_id": COMIC_ID,
            "title": "测试哔咔作品",
            "author": "作者甲, 作者乙",
            "pagesCount": 3,
            "epsCount": 2,
        }

    def episodes_all(self, comic_id: str, token: str | None = None) -> list[dict]:
        # 故意乱序，验证会按 order 排序
        return [
            {"order": 2, "title": "第2话"},
            {"order": 1, "title": "第1话"},
        ]

    def episode_pages_all(self, comic_id: str, order: int, token: str | None = None) -> list[dict]:
        if order == 2:
            return [
                {
                    "media": {
                        "fileServer": "https://img.example",
                        "files": ["p3.webp"],
                        "path": "p3.webp",
                        "originalName": "3.webp",
                    }
                }
            ]
        return [
            {
                "media": {
                    "fileServer": "https://img.example",
                    "files": ["p1.jpg"],
                    "path": "p1.jpg",
                    "originalName": "1.jpg",
                }
            },
            {
                "media": {
                    "fileServer": "https://img.example",
                    "path": "p2.png",
                    "originalName": "2.png",
                }
            },
        ]

    def download_image(self, url: str, token: str | None = None) -> bytes:
        self.downloaded.append(url)
        if self.fail_url_part and self.fail_url_part in url:
            raise PicaError("模拟图片失败")
        return TINY_PNG


class SigningTest(unittest.TestCase):
    def test_sign_matches_reference(self):
        self.assertEqual(
            sign_request("GET", COMIC_ID.join(["comics/", ""]), "1700000000"),
            "a88aba9a59f9799c01c4618978829afa651ad799d669f4b3e99277d2c839ea3c",
        )

    def test_headers(self):
        headers = build_headers("GET", f"comics/{COMIC_ID}", "1700000000")
        self.assertEqual(headers["api-key"], "C69BAF41DA5ABD1FFEDC6D2FEA56B")
        self.assertEqual(headers["nonce"], "b1ab87b4800d4d4590a11701b8551afa")
        self.assertEqual(headers["time"], "1700000000")
        self.assertEqual(
            headers["signature"], sign_request("GET", f"comics/{COMIC_ID}", "1700000000")
        )
        self.assertNotIn("authorization", headers)

        with_token = build_headers("GET", f"comics/{COMIC_ID}", "1700000000", "tok123")
        self.assertEqual(with_token["authorization"], "tok123")


class PicaUtilsTest(unittest.TestCase):
    def test_parse_targets(self):
        self.assertEqual(parse_pica_target(f"/pica {COMIC_ID}"), ("id", COMIC_ID))
        self.assertEqual(parse_pica_target(f"/pica{COMIC_ID.upper()}"), ("id", COMIC_ID))
        self.assertEqual(parse_pica_target("/哔咔 关键词"), ("keyword", "关键词"))
        self.assertEqual(parse_pica_target("/pica 进击的巨人"), ("keyword", "进击的巨人"))
        self.assertEqual(
            parse_pica_target(f"/pica https://pica.life/comics/{COMIC_ID}"), ("id", COMIC_ID)
        )
        self.assertEqual(
            parse_pica_target(f"/pica https://manhuapica.com/123/{COMIC_ID}?from=share"),
            ("id", COMIC_ID),
        )
        self.assertIsNone(parse_pica_target("/pica"))
        self.assertIsNone(parse_pica_target("   "))
        self.assertTrue(is_pica_id(COMIC_ID.upper()))
        self.assertFalse(is_pica_id("422866"))

    def test_image_paths_and_url(self):
        media = {"files": ["a.jpg", "b.jpg", "a.jpg"], "path": "c.jpg"}
        self.assertEqual(pick_image_paths(media), ["a.jpg", "b.jpg", "c.jpg"])
        self.assertEqual(pick_image_paths({"path": "only.jpg"}), ["only.jpg"])
        self.assertEqual(
            build_image_url("https://img.example/", "x/y.jpg"),
            "https://img.example/static/x/y.jpg",
        )
        self.assertEqual(
            build_image_url("https://img.example", "https://cdn.example/z.jpg"),
            "https://cdn.example/z.jpg",
        )
        with self.assertRaises(ValueError):
            build_image_url("", "x.jpg")

    def test_summary_and_search_format(self):
        info = AlbumInfo(
            requested_id=COMIC_ID,
            album_id=COMIC_ID,
            name="测试哔咔作品",
            authors=["作者甲", "作者乙"],
            page_count=0,
            chapter_count=2,
            source="PICA",
        )
        text = format_pica_summary(info)
        self.assertIn(f"📖 哔咔 {COMIC_ID}", text)
        self.assertIn("名称：测试哔咔作品", text)
        self.assertIn("作者：作者甲、作者乙", text)
        self.assertIn("章节：2 章 · 页数下载时统计", text)

        info.page_count = 42
        self.assertIn("章节：2 章 · 共 42 页", format_pica_summary(info))

        empty = format_pica_search({"docs": [], "total": 0}, "不存在")
        self.assertIn("没有搜到", empty)

        result = {
            "docs": [
                {"_id": COMIC_ID, "title": "标题一", "author": "作者甲", "totalLikes": 9},
                {"_id": "aaaaaaaaaaaaaaaaaaaaaaaa", "title": "标题二", "author": "作者乙"},
                {"_id": "bbbbbbbbbbbbbbbbbbbbbbbb", "title": "标题三", "author": "作者丙"},
            ],
            "total": 3,
        }
        text = format_pica_search(result, "标题", max_items=2)
        self.assertIn("标题一", text)
        self.assertIn(COMIC_ID, text)
        self.assertIn("作者甲", text)
        self.assertNotIn("标题三", text)
        self.assertIn("共 3 条", text)


class PicaAuthTest(unittest.TestCase):
    def setUp(self) -> None:
        clear_token_cache()

    def tearDown(self) -> None:
        clear_token_cache()

    def test_login_saved_and_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakePicaClient()
            auth = PicaAuth(client, Path(tmp), "user@example.com", "secret-pass")
            token = auth.get_token()
            self.assertTrue(token)
            self.assertEqual(client.login_calls, 1)
            self.assertEqual(parse_token_expire(token) > time.time(), True)

            raw = (Path(tmp) / "pica_token.json").read_text(encoding="utf-8")
            data = json.loads(raw)
            self.assertEqual(data["token"], token)
            self.assertNotIn("secret-pass", raw)

            # 另一个实例（模拟下一次请求）直接读缓存，不再登录
            clear_token_cache()
            client2 = FakePicaClient()
            auth2 = PicaAuth(client2, Path(tmp), "user@example.com", "secret-pass")
            self.assertEqual(auth2.get_token(), token)
            self.assertEqual(client2.login_calls, 0)

    def test_expired_or_mismatched_account_relogins(self):
        with tempfile.TemporaryDirectory() as tmp:
            token_file = Path(tmp) / "pica_token.json"
            token_file.write_text(
                json.dumps(
                    {
                        "account": "user@example.com",
                        "token": make_jwt(time.time() - 10),
                        "expire_at": time.time() - 10,
                    }
                ),
                encoding="utf-8",
            )
            client = FakePicaClient()
            auth = PicaAuth(client, Path(tmp), "user@example.com", "pw")
            auth.get_token()
            self.assertEqual(client.login_calls, 1)

            clear_token_cache()
            token_file.write_text(
                json.dumps(
                    {
                        "account": "other@example.com",
                        "token": make_jwt(time.time() + 3600),
                        "expire_at": time.time() + 3600,
                    }
                ),
                encoding="utf-8",
            )
            client2 = FakePicaClient()
            auth2 = PicaAuth(client2, Path(tmp), "user@example.com", "pw")
            auth2.get_token()
            self.assertEqual(client2.login_calls, 1)

    def test_relogin_forces_new_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakePicaClient()
            auth = PicaAuth(client, Path(tmp), "user@example.com", "pw")
            first = auth.get_token()
            second = auth.relogin()
            self.assertNotEqual(first, second)
            self.assertEqual(client.login_calls, 2)

    def test_missing_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            auth = PicaAuth(FakePicaClient(), Path(tmp), "", "")
            with self.assertRaises(PicaError):
                auth.get_token()
            self.assertFalse(auth.configured)

    def test_parse_token_expire(self):
        future = time.time() + 100
        self.assertAlmostEqual(parse_token_expire(make_jwt(future)), future, delta=2)
        self.assertEqual(parse_token_expire("not-a-jwt"), 0.0)
        self.assertEqual(parse_token_expire(""), 0.0)


class PicaServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        clear_token_cache()

    def tearDown(self) -> None:
        clear_token_cache()

    def _make(self, tmp: Path, client: FakePicaClient, **overrides) -> PicaService:
        settings = (
            PicaSettings(
                account="user@example.com",
                password="pw",
                work_root=None,  # type: ignore[arg-type]
            )
            if False
            else PicaSettings(account="user@example.com", password="pw", **overrides)
        )
        return PicaService(
            settings=settings,
            work_root=tmp / "work",
            token_dir=tmp / "token",
            log=QUIET_LOGGER,
            client=client,
        )

    def test_fetch_comic(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakePicaClient()
            service = self._make(Path(tmp), client)
            handle = service.fetch_comic(COMIC_ID)
            self.assertEqual(handle.info.source, "PICA")
            self.assertEqual(handle.info.album_id, COMIC_ID)
            self.assertEqual(handle.info.name, "测试哔咔作品")
            self.assertEqual(handle.info.authors, ["作者甲", "作者乙"])
            self.assertEqual(handle.info.page_count, 3)
            self.assertEqual(handle.info.chapter_count, 2)
            self.assertEqual(client.login_calls, 1)

    def test_fetch_rejects_bad_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = self._make(Path(tmp), FakePicaClient())
            with self.assertRaises(PicaError):
                service.fetch_comic("422866")

    def test_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = FakePicaClient()
            service = self._make(Path(tmp), client)
            result = service.search("测试")
            self.assertEqual(result["total"], 17)
            self.assertEqual(client.search_calls, [("测试", 1)])

    def test_download_orders_pages_and_builds_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            logger = RecordingLogger()
            service = PicaService(
                settings=PicaSettings(account="user@example.com", password="pw"),
                work_root=tmp_path / "work",
                token_dir=tmp_path / "token",
                log=logger,
                client=FakePicaClient(),
            )
            handle = service.fetch_comic(COMIC_ID)
            prepared = service.download(handle)
            self.assertEqual(len(prepared.pages), 3)
            self.assertEqual([p.chapter_index for p in prepared.pages], [1, 1, 2])
            self.assertEqual([p.page_index for p in prepared.pages], [1, 2, 1])
            self.assertEqual(prepared.failed_images, 0)
            self.assertEqual(prepared.failed_chapters, 0)
            self.assertEqual(handle.info.page_count, 3)
            self.assertEqual(handle.info.chapter_count, 2)
            for page in prepared.pages:
                self.assertTrue(page.path.is_file())
                # 追加 1 个随机字节防原图哈希风控
                self.assertEqual(page.path.stat().st_size, len(TINY_PNG) + 1)
            self.assertEqual(len(prepared.pdfs), 1)
            payload = prepared.pdfs[0].read_bytes()
            self.assertTrue(payload.startswith(b"%PDF-"))
            self.assertIn("哔咔", prepared.pdfs[0].name)
            self.assertTrue(any("已下载 3 页" in t for t in logger.texts("info")))

    def test_download_failed_image_is_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client = FakePicaClient(fail_url_part="p2.png")
            service = PicaService(
                settings=PicaSettings(account="u@example.com", password="pw"),
                work_root=tmp_path / "work",
                token_dir=tmp_path / "token",
                log=QUIET_LOGGER,
                client=client,
            )
            handle = service.fetch_comic(COMIC_ID)
            prepared = service.download(handle)
            self.assertEqual(len(prepared.pages), 2)
            self.assertEqual(prepared.failed_images, 1)
            self.assertEqual(handle.info.page_count, 2)

    def test_download_max_pages_rejects_and_cleans(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            service = PicaService(
                settings=PicaSettings(account="u@example.com", password="pw", max_pages=2),
                work_root=tmp_path / "work",
                token_dir=tmp_path / "token",
                log=QUIET_LOGGER,
                client=FakePicaClient(),
            )
            handle = service.fetch_comic(COMIC_ID)
            with self.assertRaises(PicaError) as ctx:
                service.download(handle)
            self.assertIn("超过插件上限", str(ctx.exception))
            work_root = tmp_path / "work"
            leftovers = list(work_root.iterdir()) if work_root.exists() else []
            self.assertEqual(leftovers, [])

    def test_auth_error_relogins_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            class ReloginClient(FakePicaClient):
                def __init__(self) -> None:
                    super().__init__()
                    self.failed_once = False

                def comic_info(self, comic_id: str, token: str | None = None) -> dict:
                    if not self.failed_once:
                        self.failed_once = True
                        raise PicaAuthError("token 过期")
                    return super().comic_info(comic_id, token)

            client = ReloginClient()
            service = PicaService(
                settings=PicaSettings(account="u@example.com", password="pw"),
                work_root=tmp_path / "work",
                token_dir=tmp_path / "token",
                log=QUIET_LOGGER,
                client=client,
            )
            handle = service.fetch_comic(COMIC_ID)
            self.assertEqual(handle.info.album_id, COMIC_ID)
            self.assertEqual(client.login_calls, 2)

    def test_friendly_errors(self):
        self.assertEqual(friendly_pica_error(PicaError("业务错误")), "业务错误")
        self.assertIn("超时", friendly_pica_error(TimeoutError("timed out")))
        self.assertIn("RuntimeError", friendly_pica_error(RuntimeError("boom")))


if __name__ == "__main__":
    unittest.main()
