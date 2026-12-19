"""Imports are checked inside functions too, where circular dependencies often hide."""

import ast
import re
from collections import Counter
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


def test_internal_functions_and_methods_have_references():
    """Skip framework registrations and dunders. Include references in tests."""
    names = Counter()
    helpers = []
    for directory in (ROOT / "streamarr", ROOT.parent / "tests"):
        for path in directory.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            names.update(re.findall(r"\w+", source))
            if directory == ROOT.parent / "tests":
                continue
            module = ast.parse(source)
            methods = [
                method
                for cls in module.body
                if isinstance(cls, ast.ClassDef)
                for method in cls.body
            ]
            for node in [*module.body, *methods]:
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and (
                        node.name.startswith("_")
                        or (node in methods and path.parent.name == "services")
                    )
                    and not node.name.startswith("__")
                    and not node.decorator_list
                ):
                    helpers.append((path.relative_to(ROOT), node.lineno, node.name))

    unused = [
        f"{path}:{line} {name}" for path, line, name in helpers if names[name] == 1
    ]
    assert not unused, "Unreferenced internal functions:\n" + "\n".join(unused)


def test_nontrivial_functions_do_not_repeat_the_same_body():
    """Compare executable statements, even across different names or docstrings."""
    seen = {}
    copies = []
    for path in sorted((ROOT / "streamarr").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = node.body[1:] if ast.get_docstring(node) is not None else node.body
            if len(body) < 3 or node.end_lineno - body[0].lineno < 7:
                continue
            key = tuple(map(ast.dump, body))
            here = f"{path.relative_to(ROOT)}:{node.lineno} {node.name}"
            original = seen.setdefault(key, here)
            if original != here:
                copies.append(f"{here} repeats {original}")
    assert not copies, "\n".join(copies)
