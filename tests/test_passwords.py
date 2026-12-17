"""密码生成测试：固定 / 随机 / 日期星期 / 开放 API 句子，以及密码图片。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_PARENT = PLUGIN_ROOT.parent
for path in (PLUGIN_ROOT, PACKAGE_PARENT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from astrbot_plugin_jmcomic.jm.passwords import (
    BAIJIAXING,
    COMMON_HANZI,
    QIANZIWEN,
    SOURCE_DATE,
    SOURCE_FIXED,
    SOURCE_RANDOM,
    SOURCE_SENTENCE,
    PasswordError,
    clean_sentence,
    date_password,
    extract_sentence,
    generate_password,
    random_password,
)
from astrbot_plugin_jmcomic.jm.service import JmSettings

from tests.stubs import RecordingLogger

SYMBOLS = "!@#$%^&*"


class RandomPasswordTest(unittest.TestCase):
    def test_default_includes_every_enabled_class(self):
        for _ in range(20):
            pwd = random_password(
                length=12,
                digits=True,
                lowercase=True,
                uppercase=True,
                symbols=True,
                chinese=False,
            )
            self.assertEqual(len(pwd), 12)
            self.assertTrue(any(c.isdigit() for c in pwd))
            self.assertTrue(any(c.islower() for c in pwd))
            self.assertTrue(any(c.isupper() for c in pwd))
            self.assertTrue(any(c in SYMBOLS for c in pwd))

    def test_only_digits(self):
        pwd = random_password(
            length=20,
            digits=True,
            lowercase=False,
            uppercase=False,
            symbols=False,
            chinese=False,
        )
        self.assertEqual(len(pwd), 20)
        self.assertTrue(pwd.isdigit())

    def test_custom_symbols_only(self):
        pwd = random_password(
            length=16,
            digits=False,
            lowercase=False,
            uppercase=False,
            symbols=True,
            symbol_chars="!@",
        )
        self.assertEqual(set(pwd), {"!", "@"})

    def test_chinese_sources(self):
        for source, pool in (
            ("常用汉字", COMMON_HANZI),
            ("千字文", QIANZIWEN),
            ("百家姓", BAIJIAXING),
        ):
            with self.subTest(source=source):
                pwd = random_password(
                    length=8,
                    digits=False,
                    lowercase=False,
                    uppercase=False,
                    symbols=False,
                    chinese=True,
                    chinese_source=source,
                )
                self.assertEqual(len(pwd), 8)
                self.assertTrue(all(ch in pool for ch in pwd))

    def test_custom_chinese_fallback_and_filtering(self):
        pwd = random_password(
            length=10,
            digits=False,
            lowercase=False,
            uppercase=False,
            symbols=False,
            chinese=True,
            chinese_source="自定义",
            chinese_custom_chars="天 地甲 乙",
        )
        self.assertTrue(set(pwd) <= set("天地甲乙"))
        fallback = random_password(
            length=6,
            digits=False,
            lowercase=False,
            uppercase=False,
            symbols=False,
            chinese=True,
            chinese_source="自定义",
            chinese_custom_chars="   ",
        )
        self.assertTrue(all(ch in COMMON_HANZI for ch in fallback))

    def test_no_class_enabled_falls_back_to_digits_and_lowercase(self):
        pwd = random_password(
            length=30,
            digits=False,
            lowercase=False,
            uppercase=False,
            symbols=False,
            chinese=False,
        )
        self.assertTrue(all(c in "0123456789abcdefghijklmnopqrstuvwxyz" for c in pwd))

    def test_length_is_clamped(self):
        pwd = random_password(
            length=0, digits=True, lowercase=False, uppercase=False, symbols=False
        )
        self.assertEqual(len(pwd), 1)
        long_pwd = random_password(
            length=999, digits=True, lowercase=False, uppercase=False, symbols=False
        )
        self.assertEqual(len(long_pwd), 128)


class DatePasswordTest(unittest.TestCase):
    def test_default_format(self):
        moment = datetime(2026, 12, 18, 9, 5, 7)
        self.assertEqual(date_password("", moment), "20261218星期五")

    def test_custom_format_and_placeholders(self):
        moment = datetime(2026, 1, 2, 9, 5, 7)
        self.assertEqual(
            date_password("{yyyy}-{mm}-{dd}_{weekday}_{weekday_num}_{time}_{yy}", moment),
            "2026-01-02_星期五_5_0905_26",
        )
        self.assertEqual(date_password("{date}{hour}{minute}{second}", moment), "20260102090507")

    def test_invalid_template_falls_back_to_default(self):
        moment = datetime(2026, 12, 18)
        self.assertEqual(date_password("{unknown}", moment), "20261218星期五")
        self.assertEqual(date_password("   ", moment), "20261218星期五")


class SentenceHelpersTest(unittest.TestCase):
    def test_extract_plain_and_json(self):
        self.assertEqual(extract_sentence("第一行\n第二行"), "第一行")
        self.assertEqual(extract_sentence('{"hitokoto": "人生如逆旅"}'), "人生如逆旅")
        self.assertEqual(extract_sentence('{"data": {"content": "嵌套内容"}}'), "嵌套内容")
        self.assertEqual(extract_sentence('{"sentence": "english sentence"}'), "english sentence")
        self.assertEqual(extract_sentence('{"other": 1}'), "")
        self.assertEqual(extract_sentence("   "), "")

    def test_clean_sentence(self):
        self.assertEqual(clean_sentence("你好， 世界！abc 123"), "你好世界abc123")
        self.assertEqual(clean_sentence("你好， 世界！abc 123", max_length=4), "你好世界")
        self.assertEqual(
            clean_sentence("你好， 世界！abc 123", keep_punctuation=True),
            "你好，世界！abc123",
        )
        with self.assertRaises(PasswordError):
            clean_sentence("，。！？ \n")


class GeneratePasswordTest(unittest.TestCase):
    def test_fixed_password(self):
        settings = JmSettings(password_source=SOURCE_FIXED, fixed_password="  my-pass  ")
        result = generate_password(settings)
        self.assertEqual(result.password, "my-pass")
        self.assertEqual(result.source, SOURCE_FIXED)

    def test_empty_fixed_falls_back_to_random(self):
        logger = RecordingLogger()
        settings = JmSettings(password_source=SOURCE_FIXED, fixed_password="   ", random_length=9)
        result = generate_password(settings, log=logger)
        self.assertEqual(result.source, SOURCE_RANDOM)
        self.assertEqual(len(result.password), 9)
        self.assertTrue(any("回退为随机密码" in t for t in logger.texts("warning")))

    def test_random_source(self):
        settings = JmSettings(
            password_source=SOURCE_RANDOM,
            random_length=14,
            random_digits=True,
            random_lowercase=False,
            random_uppercase=False,
            random_symbols=False,
            random_chinese=False,
        )
        result = generate_password(settings)
        self.assertEqual(result.source, SOURCE_RANDOM)
        self.assertEqual(len(result.password), 14)
        self.assertTrue(result.password.isdigit())

    def test_sentence_api_json(self):
        seen: list[tuple[str, int]] = []

        def fetcher(url: str, timeout: int) -> str:
            seen.append((url, timeout))
            return '{"hitokoto": "人生如逆旅，我亦是行人。"}'

        settings = JmSettings(
            password_source=SOURCE_SENTENCE,
            sentence_api_url="https://example.com/sentence",
            sentence_max_length=5,
            timeout=7,
        )
        result = generate_password(settings, fetcher=fetcher)
        self.assertEqual(result.password, "人生如逆旅")
        self.assertEqual(result.source, SOURCE_SENTENCE)
        self.assertEqual(seen, [("https://example.com/sentence", 7)])

    def test_sentence_api_plain_text(self):
        settings = JmSettings(
            password_source=SOURCE_SENTENCE,
            sentence_max_length=8,
            sentence_keep_punctuation=False,
        )
        result = generate_password(settings, fetcher=lambda url, timeout: "Hello, World! 你好世界")
        self.assertEqual(result.password, "HelloWor")
        self.assertEqual(result.source, SOURCE_SENTENCE)

    def test_sentence_api_failure_falls_back_to_random(self):
        logger = RecordingLogger()
        settings = JmSettings(
            password_source=SOURCE_SENTENCE,
            random_length=11,
            random_symbols=False,
            random_chinese=False,
        )

        def broken(url: str, timeout: int) -> str:
            raise TimeoutError("timed out")

        result = generate_password(settings, log=logger, fetcher=broken)
        self.assertEqual(result.source, SOURCE_RANDOM)
        self.assertEqual(len(result.password), 11)
        warnings = logger.texts("warning")
        self.assertTrue(any("开放 API 获取句子密码失败" in t for t in warnings))
        self.assertFalse(any(result.password in t for t in logger.texts()))

    def test_sentence_api_invalid_url_falls_back(self):
        settings = JmSettings(
            password_source=SOURCE_SENTENCE,
            sentence_api_url="file:///etc/passwd",
            random_length=6,
        )
        result = generate_password(settings)
        self.assertEqual(result.source, SOURCE_RANDOM)
        self.assertEqual(len(result.password), 6)

    def test_date_source(self):
        settings = JmSettings(password_source=SOURCE_DATE, date_password_format="{yyyy}{mm}{dd}")
        result = generate_password(settings, now=datetime(2026, 12, 18, 10, 0))
        self.assertEqual(result.password, "20261218")
        self.assertEqual(result.source, SOURCE_DATE)


class PasswordImageTest(unittest.TestCase):
    def test_render_ascii_password_png(self):
        from astrbot_plugin_jmcomic.jm.password_image import render_password_image

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "nested" / "password.png"
            try:
                rendered = render_password_image("Abc123!@#", out)
            except Exception as exc:
                message = str(exc)
                if "缺少" in message or "字体" in message:
                    self.skipTest(message)
                raise
            self.assertEqual(rendered, out)
            data = out.read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG"))
            from PIL import Image

            with Image.open(out) as image:
                self.assertGreaterEqual(image.width, 360)
                self.assertGreater(image.height, 80)

    def test_empty_password_rejected(self):
        from astrbot_plugin_jmcomic.jm.password_image import (
            PasswordImageError,
            render_password_image,
        )

        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(PasswordImageError):
            render_password_image("", Path(tmp) / "p.png")


if __name__ == "__main__":
    unittest.main()
