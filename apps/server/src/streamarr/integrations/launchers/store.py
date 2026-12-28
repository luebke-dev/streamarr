"""Shared on-screen library for the three command-line stores."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from . import agent
from .catalog import Launcher
from .install import SetupError, progress_dialog
from .inventory import Installation, encode
from .store_client import Store


def _dialog(title: str, *args: str, rows: str = "") -> str:
    result = subprocess.run(
        ["zenity", "--no-markup", f"--title={title}", *args],
        input=rows,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode == 0:
        return result.stdout.strip() or "ok"
    if result.returncode == 1:
        return ""
    raise SetupError("Could not display the store. Check the Wine runner.")


def choose(
    title: str,
    games: list[Installation],
    installed: dict[str, Installation],
    signed_in: bool,
) -> tuple[str, Installation | None]:
    actions = (
        [("refresh", "Refresh library"), ("logout", "Sign out")]
        if signed_in
        else [("login", "Sign in")]
    )
    rows = [f"{action}\n{label}\nAccount" for action, label in actions]
    rows.extend(
        f"game{i}\n{game.title}\n{'Play' if game.ref in installed else 'Install'}"
        for i, game in enumerate(games)
    )
    selected = _dialog(
        title,
        "--list",
        "--width=840",
        "--height=600",
        "--text=Select a game or an account action.",
        "--column=ID",
        "--column=Game",
        "--column=Action",
        "--hide-column=1",
        "--print-column=1",
        "--ok-label=Select",
        "--cancel-label=Close",
        rows="\n".join(rows) + "\n",
    )
    if selected in {action for action, _ in actions}:
        return selected, None
    if selected.startswith("game") and selected[4:].isdecimal():
        index = int(selected[4:])
        if index < len(games):
            game = games[index]
            return ("play" if game.ref in installed else "install"), game
    return "close", None


def _install(store: Store, game: Installation) -> None:
    if not _dialog(
        store.launcher.title,
        "--question",
        "--default-cancel",
        f"--text=Download and install {game.title} in your personal game profile?",
        "--ok-label=Install",
    ):
        return
    with progress_dialog("Downloading and installing the game…"):
        store.install(game)
    # A user can close the stream before the next background scan runs.
    if os.getenv("STREAMARR_LAUNCHER_BINDING") and agent.OUTBOX.is_dir():
        agent.write_report(
            agent.OUTBOX, encode(store.launcher, list(store.installed().values()))
        )


def _browse(store: Store) -> None:
    signed_in = store.signed_in()
    library: list[Installation] = []
    refresh = signed_in
    new_login = not signed_in
    if not signed_in:
        agent.report_library(store.key, [], status="login")
    while True:
        try:
            if refresh:
                refresh = False
                with progress_dialog("Loading your store library…"):
                    try:
                        listing = store.library()
                        library = listing.installable
                    except (
                        SetupError,
                        OSError,
                        ValueError,
                        subprocess.SubprocessError,
                    ):
                        agent.report_library(
                            store.key, [], status="unavailable", new_login=new_login
                        )
                        raise
                    agent.report_library(
                        store.key,
                        listing.games,
                        new_login=new_login,
                        status="partial" if listing.partial else "ready",
                    )
            installed = store.installed()
            games = list(installed.values()) + [
                item for item in library if item.ref not in installed
            ]
            action, game = choose(store.launcher.title, games, installed, signed_in)
            if action == "login":
                refresh = signed_in = store.sign_in()
            elif action == "logout":
                store.sign_out()
                agent.report_library(store.key, [], status="signed_out")
                signed_in = False
                library = []
            elif action == "refresh":
                refresh = True
            elif action == "install" and game:
                _install(store, game)
            elif action == "play" and game:
                store.play(game.ref)
                return
            else:
                return
        except (SetupError, OSError, ValueError, subprocess.SubprocessError) as exc:
            message = (
                str(exc)
                if isinstance(exc, SetupError)
                else "Store action failed. Check your connection, storage and account."
            )
            _dialog(store.launcher.title, "--error", f"--text={message}")


def open_store(launcher: Launcher, home: Path, tool: Path) -> int:
    store = Store(launcher, home, tool)
    ref = os.getenv("STREAMARR_STORE_GAME")
    if ref is None:
        _browse(store)
    else:
        store.play(ref)
    return 0
