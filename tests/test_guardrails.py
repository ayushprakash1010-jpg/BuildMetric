"""Mechanical checks of the engineering rules in CLAUDE.md."""

import ast
from pathlib import Path

import buildmetric

PACKAGE = Path(buildmetric.__file__).parent


def _modules(*subpackages: str) -> list[Path]:
    roots = [PACKAGE / name for name in subpackages] or [PACKAGE]
    return sorted(path for root in roots for path in root.rglob("*.py"))


def _imported_modules(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def test_takeoff_and_excel_never_import_ai_code():
    for path in _modules("takeoff", "excel"):
        for name in _imported_modules(path):
            assert not (name == "buildmetric.ai" or name.startswith("buildmetric.ai.")), path


def test_excel_and_cli_do_no_quantity_arithmetic():
    for path in [*_modules("excel"), PACKAGE / "cli.py"]:
        assert "buildmetric.units" not in _imported_modules(path), path


def test_no_code_sets_a_verified_status():
    def is_verified(node: ast.AST | None) -> bool:
        return isinstance(node, ast.Attribute) and node.attr == "VERIFIED"

    for path in _modules():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg == "status":
                assert not is_verified(node.value), f"{path}:{node.value.lineno}"
            if isinstance(node, ast.Assign | ast.AnnAssign):
                assert not is_verified(node.value), f"{path}:{node.lineno}"
