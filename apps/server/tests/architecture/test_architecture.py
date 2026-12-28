"""Imports are checked inside functions too, where circular dependencies often hide."""

import ast
import re
from collections import Counter
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src"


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
        parts = path.relative_to(ROOT / "streamarr").parts
        if len(parts) == 1 and path.name in {
            "server.py",
            "taskiq_worker.py",
            "worker.py",
            "web.py",
        }:
            # Previously installed deployments reference these launchers directly.
            assert all(
                name.startswith("streamarr.runtime.") for _, name in imports(path)
            )
            continue
        if parts[0] in {"api", "runtime"} or "routes" in parts:
            continue
        forbidden = {"api", "runtime", "routes"}
        if "models" in parts:
            forbidden.update({"services", "tasks", "jobs"})
        for line, name in imports(path):
            if name.startswith("streamarr.") and forbidden.intersection(
                name.split(".")[1:4]
            ):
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


def test_task_names_are_explicit_unique_and_registered():
    """Moving a module must not strand jobs that have already been queued."""
    registration = ROOT / "streamarr/runtime/registry.py"
    registered = {name for _, name in imports(registration)}
    owners = {}
    for path in (ROOT / "streamarr/modules").rglob("*.py"):
        if path.name != "tasks.py" and "jobs" not in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                not isinstance(node, ast.Call)
                or ast.unparse(node.func) != "broker.task"
            ):
                continue
            module = ".".join(path.relative_to(ROOT).with_suffix("").parts)
            assert module in registered, f"Unregistered task module {module}"
            keywords = {kw.arg: kw.value for kw in node.keywords}
            assert "task_name" in keywords, f"Implicit task name in {path}"
            name = ast.literal_eval(keywords["task_name"])
            assert isinstance(name, str) and name
            assert name not in owners, (
                f"{name} registered by {module} and {owners[name]}"
            )
            owners[name] = module
    assert owners


def test_routes_use_shared_logic_instead_of_calling_http_handlers():
    """Only router composition may depend on another HTTP module."""
    routers = {}
    violations = []
    for path in (ROOT / "streamarr/modules").glob("*/routes/**/*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(
            isinstance(n, ast.Call) and getattr(n.func, "id", None) == "APIRouter"
            for n in ast.walk(tree)
        ):
            routers[".".join(path.relative_to(ROOT).with_suffix("").parts)] = path
            handlers = {
                node.name
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and any(
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and getattr(decorator.func.value, "id", None) == "router"
                    for decorator in node.decorator_list
                )
            }
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and getattr(node.func, "id", None) in handlers
                ):
                    violations.append(
                        (path.relative_to(ROOT), node.lineno, node.func.id)
                    )
    for path in routers.values():
        for line, target in imports(path):
            module, _, symbol = target.rpartition(".")
            if target in routers or (module in routers and symbol != "router"):
                violations.append((path.relative_to(ROOT), line, target))
    assert not violations


def test_route_method_and_path_are_unique():
    """Parameter names cannot distinguish two routes at dispatch time."""
    from fastapi.routing import APIRoute, APIWebSocketRoute, iter_route_contexts

    from streamarr.runtime.api import app

    seen = {}
    for context in iter_route_contexts(app.routes):
        route = context.original_route
        if not isinstance(route, (APIRoute, APIWebSocketRoute)):
            continue
        path = re.sub(r"{[^}:]+(?::str)?(?=[:}])", "{param", context.path)
        for method in getattr(route, "methods", {"WS"}):
            key = method, path
            assert key not in seen, (key, seen.get(key), route.name)
            seen[key] = route.name
