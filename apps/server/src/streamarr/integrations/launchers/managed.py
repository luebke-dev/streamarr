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

from . import pc, proton
from .install import SetupError

CONTROL = Path("/streamarr/control")
REPORTS = Path("/streamarr/reports")
PACKAGE = Path("/streamarr/package")
TEST_MARKER = Path("/tmp/streamarr-test-ready")
_PROC = Path("/proc")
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
    "umu-run",
    "proton",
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


# Proton reserves S: for its game library and T: for the Steam directory.
_INSTALL_DRIVES = {"wine": "s:", "proton": "i:"}


def destination(runner: str, attempt: uuid.UUID) -> str:
    if runner in _INSTALL_DRIVES:
        return _INSTALL_DRIVES[runner].upper() + "\\"
    return f"/streamarr/builds/{attempt}"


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
    if runner == "proton":
        expected = {
            key: os.environ.get(key)
            for key in (
                "STREAMARR_GE_PROTON",
                "STREAMARR_PROTON_VERSION",
                "STREAMARR_PROTON_PACKAGE",
                "STREAMARR_RUNTIME_PACKAGE",
            )
        }
        if (
            not all(expected.values())
            or expected["STREAMARR_GE_PROTON"] != "1"
            or data.get("proton") != expected
        ):
            raise SetupError("The reviewed GE-Proton runtime has changed.")
    if runner == "wine" and ("wine" in data or "STREAMARR_WINE_VERSION" in os.environ):
        expected = {
            key: os.environ.get(key)
            for key in ("STREAMARR_WINE_VERSION", "STREAMARR_RUNTIME_PACKAGE")
        }
        if not all(expected.values()) or data.get("wine") != expected:
            raise SetupError("The reviewed Wine runtime has changed.")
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
        if runner == "proton" and executable.suffix.lower() != ".exe":
            raise SetupError("Select a Windows executable.")
        if not stream.read(4).startswith(
            b"MZ" if runner in {"wine", "proton"} else b"\x7fELF"
        ):
            raise SetupError("Unsupported program type.")
        stream.seek(0)
        if hashlib.file_digest(stream, "sha256").hexdigest() != op["sha256"]:
            raise SetupError("The verified dependency changed.")
    return [
        *({"wine": ["wine"], "proton": ["umu-run"], "linux": []}[runner]),
        str(executable),
        *op["arguments"],
    ], cwd


def _direct(runner: str, command: list[str]) -> list[str]:
    # GE routes absolute Unix paths through start.exe /unix. Its exit
    # status only records process creation, so use the reviewed binary's
    # Windows path for installers and prerequisites.
    if runner != "proton":
        return command
    return [command[0], "Z:" + command[1].replace("/", "\\"), *command[2:]]


def execute(root: Path, operation: dict, runner: str) -> None:
    command, cwd = _program(root, operation, runner)
    subprocess.run(
        _direct(runner, command),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=300,
    )


def working_directory(command: list[str], runner: str, home: Path) -> Path:
    index = 1 if runner in {"wine", "proton"} else 0
    exe = Path(command[index])
    folder = Path(os.environ.get("GAME_WORKING_DIR") or exe.parent)
    if not folder.is_absolute() or not folder.is_dir():
        raise SetupError("Select an existing, absolute game working directory.")
    if os.environ.get("STREAMARR_BUILD_PHASE") in {"test", "play"}:
        return prepare_player(command, runner, home, folder)
    if os.environ.get("STREAMARR_GAME_WORKSPACE") == "1":
        if exe.parent != folder or exe.suffix.lower() != ".exe":
            raise SetupError(
                "Select a Windows executable in the read-only game directory."
            )
        folder = pc.prepare_workspace(folder.resolve(), home)
        command[index] = str(folder / exe.name)
    return folder


def prepare_player(command: list[str], runner: str, home: Path, cwd: Path) -> Path:
    index = 1 if runner in {"wine", "proton"} else 0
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
    folder = pc.prepare_workspace(
        source,
        home,
        private=private,
        split=(exe.parent, cwd),
        writable=tuple(policy.get("writable", ())),
        writable_bytes=policy.get("writable_bytes", 0),
    )
    command[index] = str(folder / exe.relative_to(source))
    return folder / cwd.relative_to(source)


def _maps_game(root: Path, identity: tuple[bytes, bytes, bytes]) -> bool:
    # Wine may map executable sections anonymously after relocation. The PE
    # header still comes from the reviewed file. A wrapper's argv is no proof.
    name, device, inode = identity
    try:
        if (root / "comm").read_bytes().rstrip(b"\n").lower() != name:
            return False
        with (root / "maps").open("rb") as maps:
            for line in maps:
                fields = line.split(None, 5)
                if len(fields) >= 5 and fields[2:5] == [b"00000000", device, inode]:
                    return True
    except OSError:
        return False  # A bootstrap process can disappear between samples.
    return False


def _mapped_process(pid: int, identity: tuple[bytes, bytes, bytes]) -> int | None:
    """Check only the launcher's process tree inside this test container."""
    pending = [pid]
    seen: set[int] = set()
    while pending and len(seen) < 512:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        root = _PROC / str(current)
        if _maps_game(root, identity):
            return current
        for children in (root / "task").glob("*/children"):
            try:
                pending.extend(int(value) for value in children.read_bytes().split())
            except OSError:
                continue
    return None


def _check_windows_game(game: subprocess.Popen, executable: Path) -> int:
    stat = executable.stat()
    device = f"{os.major(stat.st_dev):02x}:{os.minor(stat.st_dev):02x}"
    identity = (
        os.fsencode(executable.name)[:15].lower(),
        device.encode(),
        str(stat.st_ino).encode(),
    )
    running = None
    since = time.monotonic()
    ready = False
    try:
        while True:
            try:
                return game.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                current = _mapped_process(game.pid, identity)
                if running != current:
                    if ready:
                        TEST_MARKER.unlink(missing_ok=True)
                        ready = False
                    running, since = current, time.monotonic()
                elif (
                    running is not None and not ready and time.monotonic() - since >= 5
                ):
                    TEST_MARKER.touch(mode=0o600, exist_ok=False)
                    ready = True
    finally:
        if ready:
            TEST_MARKER.unlink(missing_ok=True)


def test_launch(command: list[str], cwd: Path) -> int:
    """A compositor or the prefix initializer alone must never pass the launch check."""
    with subprocess.Popen(command, cwd=cwd) as game:
        if command[0] in {"wine", "umu-run"}:
            return _check_windows_game(game, Path(command[1]))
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
        or op.get("proton") != policy.get("proton")
        or any(op[k] != policy[k] for k in ("runner", "attempt", "image", "stamp"))
    ):
        raise SetupError("Expired or modified setup approval.")
    consumed.add(key)
    _report("dependency", last=key)
    execute(PACKAGE, op, policy["runner"])
    return key


def proton_session(command: list[str], home: Path) -> int:
    """Use the per-game Linux runner's GE tool for a reviewed offline program."""
    phase = os.environ["STREAMARR_BUILD_PHASE"]
    target = _target()
    _policy("proton", target)
    if phase not in {"setup", "test", "play"} or target.parent != Path(
        "/streamarr/builds"
    ):
        raise SetupError("Invalid managed GE-Proton profile.")
    with proton.environment(Path(command[0]), home) as env:
        # Only pass already mounted files into the nested Steam runtime.
        env["PRESSURE_VESSEL_FILESYSTEMS_RO"] = str(
            PACKAGE if phase == "setup" else target
        )
        env["PRESSURE_VESSEL_FILESYSTEMS_RW"] = str(target) if phase == "setup" else ""
        previous = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            cmd = ["umu-run", *command]
            if phase == "setup":
                return setup(cmd, "proton")
            cwd = working_directory(cmd, "proton", home)
            if phase == "test":
                return test_launch(cmd, cwd)
            return subprocess.run(cmd, cwd=cwd).returncode
        finally:
            for k, v in previous.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def setup(command: list[str], runner: str) -> int:
    target = _target()
    policy = _policy(runner, target)
    expected, cwd = _program(PACKAGE, policy["main"], runner)
    if command != expected or not os.statvfs(PACKAGE).f_flag & os.ST_RDONLY:
        raise SetupError("The selected installer has changed.")
    os.environ["STREAMARR_INSTALL_TARGET"] = str(target)
    # The destination has the manager's group as its inherited group.
    os.umask(0o002)
    if runner in {"wine", "proton"}:
        devices = Path(os.environ["WINEPREFIX"]) / "dosdevices"
        if runner == "proton":
            devices.mkdir(parents=True, mode=0o700, exist_ok=True)
        mapped = devices / _INSTALL_DRIVES[runner]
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
            _direct(runner, command),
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
