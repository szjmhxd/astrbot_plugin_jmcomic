"""插件入口结构检查（对齐 AstrBot 官方插件开发规范）。

- 插件类必须定义在 main.py 并继承 ``Star``；
- 所有指令 / 正则 Handler 必须写在插件类中，签名为 ``(self, event)`` 的 async 方法；
- 使用 AstrBot 自动发现，不使用已弃用的 ``@register``；
- 只通过 ``astrbot.api`` 公共接口访问框架，不导入 ``astrbot.core`` 内部模块。
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
MAIN_PY = PLUGIN_ROOT / "main.py"

HANDLER_DECORATORS = {"command", "regex"}


def _decorator_name(node: ast.expr) -> str | None:
    """返回 ``@filter.xxx`` 形式的装饰器末段名称。"""
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "filter"
    ):
        return func.attr
    return None


class PluginStructureTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = ast.parse(MAIN_PY.read_text(encoding="utf-8"), filename=str(MAIN_PY))

    def test_star_subclass_defined_in_main(self):
        star_classes = [
            node
            for node in self.tree.body
            if isinstance(node, ast.ClassDef)
            and any(
                (isinstance(base, ast.Name) and base.id == "Star")
                or (isinstance(base, ast.Attribute) and base.attr == "Star")
                for base in node.bases
            )
        ]
        self.assertEqual(len(star_classes), 1, "main.py 应定义唯一一个 Star 子类")
        self.assertTrue(star_classes[0].name.endswith("Plugin"))

    def test_handlers_are_async_methods_inside_plugin_class(self):
        handlers = 0
        for node in self.tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            is_star = any(
                (isinstance(base, ast.Name) and base.id == "Star")
                or (isinstance(base, ast.Attribute) and base.attr == "Star")
                for base in node.bases
            )
            if not is_star:
                continue
            for fn in node.body:
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                names = {
                    name
                    for deco in fn.decorator_list
                    if (name := _decorator_name(deco)) is not None
                }
                if not (names & HANDLER_DECORATORS):
                    continue
                handlers += 1
                with self.subTest(handler=fn.name):
                    self.assertIsInstance(fn, ast.AsyncFunctionDef, "Handler 必须是 async 方法")
                    args = [arg.arg for arg in fn.args.args]
                    self.assertEqual(args[:2], ["self", "event"])
                    self.assertLessEqual(len(args), 2, "Handler 不能声明额外必选参数")
        self.assertGreaterEqual(handlers, 6, "至少应注册 /jm、/pica、帮助与自检等 Handler")

    def test_no_top_level_handlers(self):
        """官方要求所有处理函数都写在插件类中。"""
        for node in self.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for deco in node.decorator_list:
                    self.assertIsNone(
                        _decorator_name(deco), f"顶层函数 {node.name} 不应带 filter 装饰器"
                    )

    def test_no_deprecated_register_decorator(self):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom):
                names = {alias.name for alias in node.names}
                self.assertNotIn("register", names, "应使用自动发现而非 @register")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, "register")

    def test_only_public_astrbot_api_imports(self):
        for node in ast.walk(self.tree):
            modules: list[str] = []
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            for module in modules:
                if module.startswith("astrbot"):
                    self.assertFalse(
                        module.startswith(("astrbot.core", "astrbot.dashboard")),
                        f"不应导入 AstrBot 内部模块：{module}",
                    )
                    self.assertTrue(
                        module == "astrbot.api" or module.startswith("astrbot.api."),
                        f"只能从 astrbot.api 公共路径导入：{module}",
                    )


if __name__ == "__main__":
    unittest.main()
