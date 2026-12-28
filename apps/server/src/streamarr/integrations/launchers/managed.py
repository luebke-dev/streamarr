"""Run a reviewed setup without requiring a logged-in player or a shell.

Policy is a small, read-only manager bind, separate from installer output.
Reports are progress hints, never authorization or permission to publish.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

from . import pc
from .install import SetupError

CONTROL = Path("/streamarr/control")
REPORTS = Path("/streamarr/reports")
PACKAGE = Path("/streamarr/package")
TEST_MARKER = Path("/tmp/streamarr-test-ready")
MAX_COMMANDS = 12
_DENIED = {
    "sh",
    "bash",
    "zsh",
    "fish",
    "dash",
    "env",
    "sudo",
    "su",
    "doas",
    "pkexec",
    "runas",
    "reg",
    "regedit",
    "msiexec",
    "powershell",
    "pwsh",
    "cmd",
    "command",
    "wscript",
    "cscript",
    "rundll32",
    "mshta",
    "regsvr32",
    "python",
    "python3",
    "ruby",
    "node",
    "perl",
    "apt",
    "apt-get",
    "curl",
    "wget",
    "wine",
    "wineserver",
}


def operation_key(operation: dict) -> str:
    return hashlib.sha256(
        json.dumps(operation, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_command(executable: str, arguments: list[str], working: str) -> None:
    for name in (executable, working or "root"):
        if (
            len(name) > 1024
            or any(p in {"", ".", ".."} for p in name.split("/"))
            or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\\:]", name)
        ):
            raise ValueError("Invalid program path")
    base = Path(executable).name.lower().removesuffix(".exe")
    if (
        base in _DENIED
        or base.endswith((".sh", ".bat", ".ps1", ".cmd", ".com", ".msi", ".py"))
        or base.startswith(("python", "powershell"))
    ):
        raise ValueError("Only a reviewed package binary is allowed")
    if len(arguments) > 24 or any(
        len(arg) > 256
        or re.search(
            r"[\x00-\x1f\x60\x7f-\x9f\u202a-\u202e\u2066-\u2069$;&|<>]|(?:https?|file)://|(?:^|[/\\])\.\.",
            arg,
            re.I,
        )
        for arg in arguments
    ):
        raise ValueError("Unsafe program arguments")


def _read(name: str) -> dict:
    file = CONTROL / name
    with file.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536 or not isinstance(data := json.loads(raw), dict):
        raise SetupError("Invalid setup policy.")
    return data


def _target() -> Path:
    result = Path(os.environ["STREAMARR_BUILD_TARGET"])
    if str(uuid.UUID(result.name)) != result.name:
        raise SetupError("Invalid installation folder.")
    return result


def _policy(runner: str, target: Path) -> dict:
    data = _read("policy.json")
    if (
        data.get("attempt") != target.name
        or data.get("runner") != runner
        or data.get("stamp") != os.environ["STREAMARR_BUILD_STAMP"]
        or not os.environ.get("STREAMARR_BUILD_PIN")
        or (
            data.get("runner_pin") is not None
            and data["runner_pin"] != os.environ["STREAMARR_BUILD_PIN"]
        )
    ):
        raise SetupError("The installation plan has changed.")
    return data


def _program(root: Path, op: dict, runner: str) -> tuple[list[str], Path]:
    validate_command(op["executable"], op["arguments"], op["working"])
    executable, cwd = root / op["executable"], root / op["working"]
    if (
        not executable.is_file()
        or executable.resolve() != executable
        or cwd.resolve() != cwd
        or not cwd.is_dir()
    ):
        raise SetupError("Check the reviewed program and working folder.")
    with executable.open("rb") as stream:
        if not stream.read(4).startswith(b"MZ" if runner == "wine" else b"\x7fELF"):
            raise SetupError("Unsupported program type.")
        stream.seek(0)
        if hashlib.file_digest(stream, "sha256").hexdigest() != op["sha256"]:
            raise SetupError("The verified dependency changed.")
    return [
        *(["wine"] if runner == "wine" else []),
        str(executable),
        *op["arguments"],
    ], cwd


def execute(root: Path, operation: dict, runner: str) -> None:
    command, cwd = _program(root, operation, runner)
    subprocess.run(
        command,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=300,
    )


def prepare_player(command: list[str], runner: str, home: Path, cwd: Path) -> Path:
    index = 1 if runner == "wine" else 0
    source = _target()
    policy = _policy(runner, source)
    exe = Path(command[index])
    if (
        not cwd.is_relative_to(source)
        or not exe.is_relative_to(source)
        or cwd.resolve() != cwd
        or exe.resolve() != exe
        or not os.statvfs(source).f_flag & os.ST_RDONLY
    ):
        raise SetupError("This game needs a read-only build.")
    expected, directory = _program(source, policy["main"], runner)
    if command != expected or cwd != directory:
        raise SetupError("The launch command differs from the verified game profile.")
    for operation in policy["initialize"]:
        marker = home / (".streamarr-init-" + operation_key(operation))
        if not marker.exists():
            execute(source, operation, runner)
            marker.touch(mode=0o600, exist_ok=False)
    if not policy["workspace"]:
        return cwd

    reset = str(
        uuid.UUID(os.environ.get("STREAMARR_MOD_GENERATION", str(uuid.UUID(int=0))))
    )
    private = {}
    for kind, prefix in (
        ("saves", home / "streamarr-saves"),
        ("mods", home / "streamarr-mods" / source.name / reset),
    ):
        for path in policy[kind]:
            relative = Path(path)
            if relative.is_absolute() or ".." in relative.parts or not relative.parts:
                raise SetupError("Invalid private directory.")
            private[source / relative] = prefix / relative
    folder = pc._workspace(source, home, private=private, split=(exe.parent, cwd))
    command[index] = str(folder / exe.relative_to(source))
    return folder / cwd.relative_to(source)


def test_launch(command: list[str], cwd: Path) -> int:
    """A compositor or the prefix initializer alone must never pass the launch check."""
    with subprocess.Popen(command, cwd=cwd) as game:
        try:
            return game.wait(timeout=5)
        except subprocess.TimeoutExpired:
            TEST_MARKER.touch(mode=0o600, exist_ok=False)
            try:
                return game.wait()
            finally:
                TEST_MARKER.unlink(missing_ok=True)


def _report(state: str, *, last: str = "", code: int | None = None) -> None:
    filename = REPORTS / uuid.uuid4().hex
    data = {"state": state, "last": last, "code": code, "attempt": _target().name}
    with filename.open("x") as stream:
        json.dump(data, stream)
        os.fchmod(stream.fileno(), 0o644)
    filename.replace(REPORTS / "status.json")


def run_once(policy: dict, consumed: set[str]) -> str | None:
    if not (CONTROL / "next.json").exists():
        return None
    proposal = _read("next.json")
    op = proposal["operation"]
    key = operation_key(op)
    if key in consumed:
        return None
    if (
        len(consumed) >= MAX_COMMANDS
        or key != proposal["approval"]
        or op["expires"] <= time.time()
        or op.get("session_id") != os.environ["STREAMARR_BUILD_INSTANCE"]
        or op.get("runner_pin") != os.environ["STREAMARR_BUILD_PIN"]
        or any(op[k] != policy[k] for k in ("runner", "attempt", "image", "stamp"))
    ):
        raise SetupError("Expired or modified setup approval.")
    consumed.add(key)
    _report("dependency", last=key)
    execute(PACKAGE, op, policy["runner"])
    return key


def setup(command: list[str], runner: str) -> int:
    target = _target()
    policy = _policy(runner, target)
    expected, cwd = _program(PACKAGE, policy["main"], runner)
    if command != expected or not os.statvfs(PACKAGE).f_flag & os.ST_RDONLY:
        raise SetupError("The selected installer has changed.")
    os.environ["STREAMARR_INSTALL_TARGET"] = str(target)
    # The destination has the manager's group as its inherited group.
    os.umask(0o002)
    if runner == "wine":
        mapped = Path(os.environ["WINEPREFIX"]) / "dosdevices" / "s:"
        if mapped.exists() or mapped.is_symlink():
            raise SetupError("The setup drive letter is already in use.")
        mapped.symlink_to(target, target_is_directory=True)
    consumed: set[str] = set()
    last = ""
    deadline = policy["deadline"]
    try:
        for step in policy["before"]:
            _report("dependency", last=operation_key(step))
            execute(PACKAGE, step, runner)
        _report("running")
        with subprocess.Popen(
            command,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        ) as process:
            try:
                while process.poll() is None:
                    if time.time() >= deadline:
                        raise TimeoutError()
                    if key := run_once(policy, consumed):
                        last = key
                        _report("running", last=key)
                    time.sleep(0.5)
            finally:
                if process.poll() is None:
                    process.kill()
        if runner == "wine":
            _report("verifying", last=last)
            subprocess.run(
                ["wineserver", "-w"], check=True, timeout=max(1, deadline - time.time())
            )
        code = process.returncode
        _report("finished" if code == 0 else "failed", last=last, code=code)
        # Keep the display until the manager has acknowledged completion.
        while time.time() < deadline and code == 0:
            time.sleep(1)
        return code
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, SetupError):
        _report("failed", last=last)
        raise
