"""配置 schema 与 metadata 的完整性校验。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


class ConfigSchemaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = json.loads((PLUGIN_ROOT / "_conf_schema.json").read_text(encoding="utf-8"))

    def test_main_reads_only_defined_keys(self):
        """main.py 里 _opt(group, key) 读取的键必须在 schema 里存在。"""
        import re

        src = (PLUGIN_ROOT / "main.py").read_text(encoding="utf-8")
        pairs = re.findall(r'_opt\("([a-z_]+)",\s*"([a-z_]+)"', src)
        self.assertTrue(pairs)
        for group, key in pairs:
            with self.subTest(group=group, key=key):
                self.assertIn(group, self.schema)
                self.assertIn(key, self.schema[group]["items"])

    def test_every_item_has_type_and_default(self):
        for group, spec in self.schema.items():
            self.assertEqual(spec.get("type"), "object", group)
            for key, item in spec["items"].items():
                with self.subTest(key=key):
                    self.assertIn("type", item)
                    self.assertIn("default", item)
                    self.assertIn("description", item)


class MetadataTest(unittest.TestCase):
    def test_required_fields(self):
        text = (PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8")
        for field in ("name:", "display_name:", "desc:", "version:", "author:", "repo:"):
            self.assertIn(field, text)
        self.assertIn("name: astrbot_plugin_jmcomic", text)
        self.assertIn("aiocqhttp", text)

    def test_plugin_dir_matches_name(self):
        text = (PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8")
        self.assertIn("name: astrbot_plugin_jmcomic", text)
        self.assertEqual(PLUGIN_ROOT.name, "astrbot_plugin_jmcomic")


if __name__ == "__main__":
    unittest.main()
