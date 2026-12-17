"""纯函数测试：号码解析、文件名清理、摘要与合并转发分片。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from jm.models import AlbumInfo, PageRef
from jm.utils import (
    format_album_summary,
    parse_album_id,
    parse_cookies,
    plan_forward_cards,
    sanitize_filename,
    shorten,
)


class ParseAlbumIdTest(unittest.TestCase):
    def test_common_forms(self):
        cases = {
            "422866": "422866",
            " 422866 ": "422866",
            "JM422866": "422866",
            "jm 422866": "422866",
            "/jm 422866": "422866",
            "/jm422866": "422866",
            "/禁漫 422866": "422866",
            "禁漫 422866": "422866",
            "j m 422866": "422866",
            "-422866": "422866",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_album_id(text), expected)

    def test_invalid_forms(self):
        for text in (
            "",
            "   ",
            "/jm",
            "/jmhelp",
            "422866 你好",
            "hello",
            "0",
            "abc422866xyz",
            "12345678901",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse_album_id(text))

    def test_leading_zero_normalized(self):
        self.assertEqual(parse_album_id("00422866"), "422866")


class ParseCookiesTest(unittest.TestCase):
    def test_mixed_string(self):
        raw = " AVS=abc123; sign=xyz== ; broken ; =emptykey; empty= ; k=v=1 "
        self.assertEqual(
            parse_cookies(raw),
            {"AVS": "abc123", "sign": "xyz==", "empty": "", "k": "v=1"},
        )

    def test_empty(self):
        self.assertEqual(parse_cookies(""), {})
        self.assertEqual(parse_cookies("   ;  ; "), {})
        self.assertEqual(parse_cookies(None), {})  # type: ignore[arg-type]


class SanitizeFilenameTest(unittest.TestCase):
    def test_invalid_chars_and_trim(self):
        self.assertEqual(sanitize_filename(' a/b:c*d?"e<f>g|h '), "a_b_c_d_e_f_g_h")

    def test_reserved_and_empty(self):
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertEqual(sanitize_filename("  ...  "), "未命名")
        self.assertEqual(sanitize_filename(""), "未命名")

    def test_truncate(self):
        value = sanitize_filename("字" * 200, max_len=20)
        self.assertLessEqual(len(value), 20)

    def test_shorten(self):
        self.assertEqual(shorten("abc", 10), "abc")
        self.assertEqual(shorten("a" * 20, 10), "a" * 9 + "…")


class SummaryTest(unittest.TestCase):
    def test_summary_fields(self):
        info = AlbumInfo(
            requested_id="422866",
            album_id="430371",
            name="测试标题",
            authors=["作者甲", "作者乙"],
            page_count=31,
            chapter_count=2,
        )
        text = format_album_summary(info)
        self.assertIn("JM422866", text)
        self.assertIn("名称：测试标题", text)
        self.assertIn("作者：作者甲、作者乙", text)
        self.assertIn("2 章 · 共 31 页", text)

    def test_summary_missing_author(self):
        info = AlbumInfo("1", "1", "T", [], 1, 1)
        self.assertIn("作者：未知", format_album_summary(info))


class PlanForwardCardsTest(unittest.TestCase):
    def _pages(self, count: int, chapter: str = "第1话") -> list[PageRef]:
        return [
            PageRef(
                path=Path(f"p{i}.jpg"),
                chapter_index=1,
                chapter_title=chapter,
                page_index=i,
            )
            for i in range(1, count + 1)
        ]

    def test_chunks_and_headers(self):
        pages = self._pages(27)
        cards = plan_forward_cards(pages, 10, album_title="标题", total_pages=27)
        self.assertEqual([len(c.paths) for c in cards], [10, 10, 7])
        self.assertIn("第 1-10 页 / 共 27 页", cards[0].header)
        self.assertIn("第1话", cards[0].header)
        self.assertIn("第 21-27 页 / 共 27 页", cards[2].header)
        self.assertEqual(cards[0].paths[0], Path("p1.jpg"))

    def test_chapter_title_not_repeated_when_same_as_album(self):
        pages = self._pages(3, chapter="同名")
        cards = plan_forward_cards(pages, 10, album_title="同名")
        self.assertNotIn("\n同名", cards[0].header)

    def test_cross_chapter_chunk_has_no_chapter_line(self):
        pages = self._pages(2, "A") + [PageRef(Path(f"q{i}.jpg"), 2, "B", i) for i in range(1, 3)]
        cards = plan_forward_cards(pages, 4, album_title="T", total_pages=4)
        self.assertNotIn("\nA", cards[0].header)
        self.assertNotIn("\nB", cards[0].header)

    def test_empty_and_zero_per_card(self):
        self.assertEqual(plan_forward_cards([], 10), [])
        cards = plan_forward_cards(self._pages(3), 0)
        self.assertEqual(len(cards), 3)

    def test_size_budget_splits_into_more_cards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pages = []
            for i in range(1, 6):
                path = root / f"{i}.jpg"
                path.write_bytes(b"x" * 4)
                pages.append(
                    PageRef(path=path, chapter_index=1, chapter_title="第1话", page_index=i)
                )
            # 每页 4 字节，预算 10 字节 → 每卡最多 2 页 → [2, 2, 1]
            cards = plan_forward_cards(pages, 8, album_title="标题", total_pages=5, max_bytes=10)
            self.assertEqual([len(c.paths) for c in cards], [2, 2, 1])
            self.assertIn("第 1-2 页 / 共 5 页", cards[0].header)
            self.assertIn("第 5-5 页 / 共 5 页", cards[2].header)
            # 每卡原图总量都不超过预算
            for card in cards:
                self.assertLessEqual(sum(p.stat().st_size for p in card.paths), 10)

    def test_single_page_larger_than_budget_sent_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for index, size in enumerate((50, 3, 3), 1):
                path = root / f"{index}.jpg"
                path.write_bytes(b"x" * size)
                paths.append(
                    PageRef(path=path, chapter_index=1, chapter_title="", page_index=index)
                )
            cards = plan_forward_cards(paths, 8, max_bytes=10)
            self.assertEqual([len(c.paths) for c in cards], [1, 2])

    def test_size_budget_zero_keeps_page_limit_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for index in range(1, 4):
                path = root / f"{index}.jpg"
                path.write_bytes(b"x" * 100)
                paths.append(
                    PageRef(path=path, chapter_index=1, chapter_title="", page_index=index)
                )
            cards = plan_forward_cards(paths, 2, max_bytes=0)
            self.assertEqual([len(c.paths) for c in cards], [2, 1])


if __name__ == "__main__":
    unittest.main()
