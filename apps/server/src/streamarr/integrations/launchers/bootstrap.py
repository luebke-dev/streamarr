"""Entrypoint of the single agent bundled in the runner base."""

from __future__ import annotations

import fcntl
import os
import shlex
import subprocess
import sys
import tarfile
from contextlib import contextmanager, suppress
from pathlib import Path

from . import agent, pc, proton
from .catalog import BY_KEY, DIRECT_STORES
from .install import SetupError, ensure_installed
from .recipes import INSTALLERS
from .startup import run_launcher


def _inside(home: Path, folder: Path) -> Path:
    resolved = folder.resolve()
    if resolved == home.resolve() or not resolved.is_relative_to(home.resolve()):
        raise SetupError("This runner needs a private directory in the player's home.")
    return folder


def _prefix(home: Path, key: str) -> Path:
    # A store always runs in the Wine runner's own prefix. Per-game overrides
    # apply only to explicitly configured standalone executables.
    if key:
        return _inside(home, home / ".wine")
    return _inside(home, Path(os.getenv("WINEPREFIX") or home / ".wine"))


def _native_folder(home: Path, key: str) -> Path:
    if key == "steam":
        for relative in (
            ".local/share/Steam",
            ".steam/steam",
            ".steam/root",
            ".steam/Steam",
            "Steam",
        ):
            candidate = home / relative
            if (candidate / "steam.sh").is_file():
                return _inside(home, candidate)
        return _inside(home, home / ".local/share/Steam")
    return _inside(home, home / ".local/share/streamarr/launchers" / key / "app")


def _args(key: str) -> list[str]:
    if key == "steam":
        return shlex.split(os.environ.get("STEAM_STARTUP_FLAGS", "-bigpicture"))
    if key == "prismlauncher":
        instance = os.environ.get("STREAMARR_PRISM_INSTANCE")
        return ["--launch", instance] if instance else []
    return shlex.split(os.environ.get("GAME_ARGS", ""))


def prepare(runner: str, key: str, home: Path) -> list[str]:
    if runner not in {"linux", "wine"}:
        raise SetupError("Unknown PC runner.")
    if key and (key not in BY_KEY or BY_KEY[key].runner != runner):
        raise SetupError("The launcher is not compatible with this runner.")
    folder = home
    if runner == "wine":
        pc.configure_nvapi()
        prefix = _prefix(home, key)
        os.environ["WINEPREFIX"] = str(prefix)
        os.environ.setdefault("WINEDEBUG", "-all")
        os.environ.setdefault("WINEARCH", "win64")
        subprocess.run(["/opt/streamarr/wine.sh"], check=True)
        if os.environ.get("STREAMARR_INIT_ONLY") == "1" and not key:
            return []
        folder = _inside(home, prefix / "drive_c")
    if key:
        if runner == "linux":
            folder = _native_folder(home, key)
        executable = ensure_installed(INSTALLERS[key], folder)
        if key == "steam":
            proton.expose_to_steam(
                folder, enabled=os.environ.get("STREAMARR_GE_PROTON") == "1"
            )
        if key in DIRECT_STORES:
            # Native store tools start Windows games with the prepared prefix.
            return [str(executable)]
    else:
        executable = Path(os.environ.get("GAME_EXE", ""))
        if not executable.is_absolute() or not executable.is_file():
            raise SetupError("Select an installed game executable in the game profile.")
    return [*(["wine"] if runner == "wine" else []), str(executable), *_args(key)]


@contextmanager
def _watch_inventory(runner: str, key: str):
    process = None
    if key and os.environ.get("STREAMARR_LAUNCHER_BINDING") and agent.OUTBOX.is_dir():
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-S", sys.argv[0], "inventory", runner],
            env={"STREAMARR_LAUNCHER": key},
            stdin=subprocess.DEVNULL,
            cwd="/",
        )
    try:
        yield
    finally:
        if process:
            process.terminate()
            process.wait()


def session(runner: str, home: Path) -> int:
    key = os.environ.get("STREAMARR_LAUNCHER", "")
    # Also serialise two simultaneous cold starts targeting the same home.
    fd = os.open(
        home / ".streamarr-session", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(fd, "wb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SetupError("Another game is using this profile.") from exc
        with _watch_inventory(runner, key):
            command = prepare(runner, key, home)
            if not command:
                return 0
            if key in DIRECT_STORES:
                from .store import open_store

                status = open_store(BY_KEY[key], home, Path(command[0]))
            elif key:
                executable = Path(command[1] if runner == "wine" else command[0])
                status = run_launcher(command, executable.parent, BY_KEY[key])
            elif (
                runner == "linux"
                and os.environ.get("STREAMARR_BUILD_PHASE")
                and os.environ.get("STREAMARR_GE_PROTON") == "1"
            ):
                from .managed import proton_session

                return proton_session(command, home)
            elif os.environ.get("STREAMARR_BUILD_PHASE") == "setup":
                from .managed import setup

                return setup(command, runner)
            else:
                cwd = pc.working_directory(command, runner, home)
                if runner == "linux" and os.environ.get("STREAMARR_GE_PROTON") == "1":
                    status = proton.run_game(command, home, cwd=cwd)
                elif os.environ.get("STREAMARR_BUILD_PHASE") == "test":
                    from .managed import test_launch

                    status = test_launch(command, cwd)
                else:
                    status = subprocess.run(command, cwd=cwd).returncode
            if runner == "wine":
                # Launchers can spawn the game, then close their first process.
                subprocess.run(["wineserver", "-w"], check=True)
            return status


def main() -> None:
    match sys.argv[1:]:
        case ["check"]:
            if set(INSTALLERS) != set(BY_KEY):
                raise SystemExit("Launcher catalog and installer list disagree")
            sys.stdout.write("Streamarr runner ready\n")
        case ["inventory", runner]:
            agent.main(runner)
        case ["session", runner] if os.geteuid() == 1000:
            try:
                code = session(runner, agent.HOME)
            except (
                OSError,
                ValueError,
                tarfile.TarError,
                subprocess.SubprocessError,
                SetupError,
            ) as exc:
                message = (
                    str(exc)
                    if isinstance(exc, SetupError)
                    else (
                        "Launcher setup or startup failed. Check the runner and available storage."
                    )
                )
                sys.stderr.write(message + "\n")
                # The common headless base has no desktop dialog utility.
                # An optional GUI must never obscure the launcher's real error.
                with suppress(OSError, subprocess.TimeoutExpired):
                    subprocess.run(
                        [
                            "zenity",
                            "--error",
                            "--no-markup",
                            "--text",
                            message,
                            "--timeout=15",
                        ],
                        timeout=20,
                    )
                code = 1
            raise SystemExit(code)
        case _:
            raise SystemExit("Invalid runner invocation")
