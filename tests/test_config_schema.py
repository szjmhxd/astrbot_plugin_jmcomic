"""配置 schema、metadata 与发布材料的合规性校验（对齐 AstrBot 官方插件规范）。"""

from __future__ import annotations

import json
import re
import struct
import unittest
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent

# 官方插件开发指南 / metadata 文档列出的分类与平台适配器 key
VALID_CATEGORIES = {
    "utility",
    "ai_context",
    "entertainment",
    "game",
    "media",
    "productivity",
    "integration",
    "platform_adapter",
    "provider_adapter",
    "other",
}
VALID_PLATFORMS = {
    "aiocqhttp",
    "qq_official",
    "qq_official_webhook",
    "telegram",
    "wecom",
    "wecom_ai_bot",
    "lark",
    "dingtalk",
    "discord",
    "slack",
    "kook",
    "vocechat",
    "weixin_official_account",
    "weixin_oc",
    "satori",
    "misskey",
    "line",
    "matrix",
    "mattermost",
    "webchat",
}


class ConfigSchemaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = json.loads((PLUGIN_ROOT / "_conf_schema.json").read_text(encoding="utf-8"))

    def test_main_reads_only_defined_keys(self):
        """main.py 里 _opt(group, key) 读取的键必须在 schema 里存在。"""
        src = (PLUGIN_ROOT / "main.py").read_text(encoding="utf-8")
        pairs = re.findall(r'_opt\("([a-z_]+)",\s*"([a-z_]+)"', src)
        self.assertTrue(pairs)
        for group, key in pairs:
            with self.subTest(group=group, key=key):
                self.assertIn(group, self.schema)
                self.assertIn(key, self.schema[group]["items"])

    def test_every_item_has_type_and_default(self):
        """分组必须是 object（带 description + items），每个配置项必须声明 type/default。"""
        for group, spec in self.schema.items():
            with self.subTest(group=group):
                self.assertEqual(spec.get("type"), "object")
                self.assertIsInstance(spec.get("description"), str)
                self.assertTrue(spec["description"].strip())
                self.assertIsInstance(spec.get("items"), dict)
                self.assertTrue(spec["items"])
            for key, item in spec["items"].items():
                with self.subTest(group=group, key=key):
                    self.assertIn("type", item)
                    self.assertIn("default", item)
                    self.assertIn("description", item)
                    self.assertTrue(str(item["description"]).strip())

    def test_select_items_have_valid_options(self):
        """下拉选项必须是非空字符串列表，且默认值在选项内。"""
        for group, spec in self.schema.items():
            for key, item in spec["items"].items():
                options = item.get("options")
                if options is None:
                    continue
                with self.subTest(group=group, key=key):
                    self.assertIsInstance(options, list)
                    self.assertGreaterEqual(len(options), 2)
                    self.assertTrue(all(isinstance(opt, str) and opt for opt in options))
                    self.assertIn(item["default"], options)

    def test_sensitive_fields_are_masked(self):
        """密码、Cookie 等敏感配置必须标记 secret: true，在 WebUI 以掩码显示。"""
        for group, key in (
            ("security", "fixed_password"),
            ("network", "cookies"),
            ("pica", "password"),
        ):
            with self.subTest(group=group, key=key):
                self.assertIs(self.schema[group]["items"][key].get("secret"), True)


class MetadataTest(unittest.TestCase):
    def setUp(self) -> None:
        self.text = (PLUGIN_ROOT / "metadata.yaml").read_text(encoding="utf-8")
        self.meta = yaml.safe_load(self.text)

    def test_required_fields(self):
        """官方要求的 name/desc/version/author 必须是非空字符串，展示字段齐全。"""
        self.assertIsInstance(self.meta, dict)
        for field in ("name", "desc", "version", "author"):
            with self.subTest(field=field):
                self.assertIsInstance(self.meta.get(field), str)
                self.assertTrue(self.meta[field].strip())
        for field in ("display_name", "short_desc", "repo"):
            with self.subTest(field=field):
                self.assertIsInstance(self.meta.get(field), str)
                self.assertTrue(self.meta[field].strip())

    def test_version_is_quoted_semver_and_matches_code(self):
        """version 必须带引号、无语义化版本前缀 v，并与 main.py 的 PLUGIN_VERSION 一致。"""
        self.assertRegex(self.text, r'(?m)^version:\s*"\d+\.\d+\.\d+"\s*$')
        self.assertRegex(self.meta["version"], r"^\d+\.\d+\.\d+$")
        src = (PLUGIN_ROOT / "main.py").read_text(encoding="utf-8")
        match = re.search(r'(?m)^PLUGIN_VERSION\s*=\s*"([^"]+)"', src)
        self.assertIsNotNone(match, "main.py 缺少 PLUGIN_VERSION")
        self.assertEqual(match.group(1), self.meta["version"])
        self.assertNotIn("v1.4", self.text)

    def test_identity_and_repository_url(self):
        """插件包名小写且以 astrbot_plugin_ 开头；repo 为与 author/name 匹配的 GitHub HTTPS 地址。"""
        name = self.meta["name"]
        author = self.meta["author"]
        self.assertRegex(name, r"^astrbot_plugin_[a-z0-9_]+$")
        self.assertNotIn("/", author)
        self.assertEqual(self.meta["repo"], f"https://github.com/{author}/{name}")
        self.assertEqual(PLUGIN_ROOT.name, name)

    def test_astrbot_version_range(self):
        """astrbot_version 为不带 v 前缀的 PEP 440 范围，并声明 <5 上界。"""
        spec = self.meta["astrbot_version"]
        self.assertIsInstance(spec, str)
        self.assertRegex(spec, r"^>=\d+\.\d+(?:\.\d+)?,<\d+$")
        self.assertTrue(spec.startswith(">="))
        self.assertTrue(spec.endswith(",<5"))
        self.assertIn(f'astrbot_version: "{spec}"', self.text)

    def test_category_and_support_platforms(self):
        """分类与平台声明必须是官方允许的 key；合并转发/文件发送仅声明 aiocqhttp。"""
        self.assertIn(self.meta["category"], VALID_CATEGORIES)
        platforms = self.meta.get("support_platforms")
        self.assertIsInstance(platforms, list)
        self.assertTrue(platforms)
        self.assertTrue(set(platforms) <= VALID_PLATFORMS)
        self.assertEqual(platforms, ["aiocqhttp"])
        tags = self.meta.get("tags")
        self.assertIsInstance(tags, list)
        self.assertTrue(all(isinstance(tag, str) and tag for tag in tags))
        self.assertTrue(str(self.meta.get("social_link", "")).startswith("https://"))

    def test_logo_is_square(self):
        """logo.png 存在、为 PNG 且宽高比 1:1（官方建议 256x256）。"""
        data = (PLUGIN_ROOT / "logo.png").read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", data[16:24])
        self.assertEqual(width, height)
        self.assertEqual((width, height), (256, 256))


class ReleaseMaterialTest(unittest.TestCase):
    def test_readme_credits_and_notice(self):
        """借鉴他人设计/代码的说明与许可声明必须出现在 README / NOTICE 中。"""
        readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
        for link in (
            "https://github.com/hect0x7/JMComic-Crawler-Python",
            "https://github.com/huashuiyue07/astrbot_plugin_pica",
            "https://github.com/higashitaniyume/astrbot_plugin_hikari_jmcomic",
            "https://github.com/CLRedfield/astrbot-plugin-jmdownloader",
        ):
            with self.subTest(link=link):
                self.assertIn(link, readme)
        notice = (PLUGIN_ROOT / "NOTICE").read_text(encoding="utf-8")
        self.assertIn("MIT License", notice)
        self.assertIn("huashuiyue07", notice)
        self.assertIn("Permission is hereby granted", notice)
        license_text = (PLUGIN_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("MIT License"))

    def test_requirements_are_third_party_only(self):
        """requirements.txt 只列第三方运行时依赖，不包含 requests 或 astrbot 本体。"""
        lines = [
            line.strip()
            for line in (PLUGIN_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        self.assertTrue(lines)
        names = {re.split(r"[<>=!~\s\[]", line, maxsplit=1)[0].lower() for line in lines}
        self.assertNotIn("requests", names)
        self.assertNotIn("astrbot", names)
        self.assertIn("jmcomic", names)

    def test_gitignore_and_gitattributes_exclude_dev_artifacts(self):
        """仓库与源码压缩包都不能带缓存、虚拟环境或测试。"""
        gitignore = (PLUGIN_ROOT / ".gitignore").read_text(encoding="utf-8")
        for pattern in ("__pycache__", ".ruff_cache", ".venv"):
            with self.subTest(pattern=pattern):
                self.assertIn(pattern, gitignore)
        attrs = (PLUGIN_ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("tests export-ignore", attrs)


if __name__ == "__main__":
    unittest.main()
