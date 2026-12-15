"""Imports are checked inside functions too, where circular dependencies often hide."""

import ast
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src"


def imports(path):
    package = ".".join(path.parent.relative_to(ROOT).parts)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield node.lineno, f"{module}.{alias.name}"


def test_backend_layers_do_not_import_api_or_invert_model_dependencies():
    violations = []
    for path in (ROOT / "streamarr").rglob("*.py"):
        layer = path.relative_to(ROOT / "streamarr").parts[0]
        if layer not in {"models", "services", "worker.py", "workers"}:
            continue
        forbidden = {"api", "web"}
        if layer == "models":
            forbidden.update({"services", "worker", "workers"})
        for line, name in imports(path):
            if name.startswith("streamarr.") and name.split(".")[1] in forbidden:
                violations.append(f"{path.relative_to(ROOT)}:{line} imports {name}")
    assert not violations, "\n".join(violations)
