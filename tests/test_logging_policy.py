"""日志与网络库规范测试。

插件市场审核硬性要求：日志只能从 ``astrbot.api`` 取，禁止标准库 logging；
网络请求禁止 ``requests``（JM 走 jmcomic 自带的 curl_cffi，哔咔走标准库 urllib）。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_FILES = [
    PLUGIN_ROOT / "main.py",
    *sorted((PLUGIN_ROOT / "jm").glob("*.py")),
    *sorted((PLUGIN_ROOT / "pica").glob("*.py")),
]

BANNED = (
    (re.compile(r"^\s*import\s+logging\b", re.MULTILINE), "import logging"),
    (re.compile(r"^\s*from\s+logging\s+import\b", re.MULTILINE), "from logging import"),
    (re.compile(r"\blogging\.(getLogger|Logger)\b"), "logging.getLogger / logging.Logger"),
    (re.compile(r"^\s*import\s+requests\b", re.MULTILINE), "import requests"),
    (re.compile(r"^\s*from\s+requests\s+import\b", re.MULTILINE), "from requests import"),
)


class PolicyTest(unittest.TestCase):
    def test_runtime_files_exist(self):
        self.assertTrue(RUNTIME_FILES[0].exists(), "找不到 main.py")
        self.assertGreaterEqual(len(RUNTIME_FILES), 5)

    def test_no_banned_imports(self):
        for path in RUNTIME_FILES:
            src = path.read_text(encoding="utf-8")
            for pattern, label in BANNED:
                with self.subTest(file=path.name, rule=label):
                    self.assertIsNone(pattern.search(src), f"{path.name} 出现禁用写法：{label}")

    def test_core_modules_do_not_import_astrbot(self):
        """核心模块保持可离线单测，不直接依赖 AstrBot 运行时。"""
        for folder in ("jm", "pica"):
            for path in sorted((PLUGIN_ROOT / folder).glob("*.py")):
                src = path.read_text(encoding="utf-8")
                with self.subTest(file=f"{folder}/{path.name}"):
                    self.assertNotIn("from astrbot", src)
                    self.assertNotIn("import astrbot", src)


if __name__ == "__main__":
    unittest.main()
