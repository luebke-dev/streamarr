"""Adapters for the pinned, unprivileged store tools in a Wine runner."""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any

from . import store_auth, wine
from .catalog import DIRECT_STORES, Launcher
from .install import SetupError
from .inventory import Installation, installation
from .scanner import gog_folder, scan, store_root

_MAX_JSON = 32 * 1024**2
_UNAVAILABLE = "Cannot load the store library. Check the connection or sign in again."
_MISSING = "This installation is unavailable. Open the store and check the game."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _gog_products(token: str):
    """gogdl manages authentication and downloads, but does not list owned titles."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    for page in range(1, 201):
        request = urllib.request.Request(
            f"https://embed.gog.com/account/getFilteredProducts?mediaType=1&page={page}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        with opener.open(request, timeout=30) as reply:
            raw = reply.read(_MAX_JSON + 1)
        if len(raw) > _MAX_JSON:
            raise SetupError(_UNAVAILABLE)
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("products"), list):
            raise SetupError(_UNAVAILABLE)
        yield from data["products"]
        if page >= int(data["totalPages"]):
            return
    raise SetupError(_UNAVAILABLE)


@dataclass(frozen=True)
class StoreListing:
    games: list[Installation]
    unsupported: set[str]
    partial: bool

    @property
    def installable(self) -> list[Installation]:
        return [game for game in self.games if game.ref not in self.unsupported]


def _titles(launcher: Launcher, products) -> StoreListing:
    games: dict[str, Installation] = {}
    unsupported = set()
    conflicting = set()
    partial = False
    for product in products:
        if launcher.key == "amazon" and isinstance(product, dict):
            product = product.get("product")
        if not isinstance(product, dict):
            partial = True
            continue
        if launcher.key == "epic":
            ref, name = product.get("app_name"), product.get("app_title")
        else:
            ref, name = product.get("id"), product.get("title")
        if type(ref) is int:
            ref = str(ref)
        game = installation(launcher, launcher.key, ref, name)
        if not game:
            partial = True
            continue
        if games.setdefault(game.ref, game) != game:
            conflicting.add(game.ref)
            partial = True
        if launcher.key == "gog":
            # The personal launcher installs Windows packages. Keep other
            # platforms in library observations but never offer them to Wine.
            platforms = product.get("worksOn") or {}
            if not isinstance(platforms, dict) or not platforms.get("Windows", True):
                unsupported.add(game.ref)
    # Reject conflicting names for the same product even when a later
    # page repeats the first entry. Resync before offering that install.
    for ref in conflicting:
        games.pop(ref)
    return StoreListing(
        sorted(games.values(), key=lambda row: row.title.casefold()),
        unsupported,
        partial,
    )


class Store:
    def __init__(self, launcher: Launcher, home: Path, tool: Path):
        if launcher.key not in DIRECT_STORES:
            raise SetupError("Unknown store.")
        self.launcher = launcher
        self.key = launcher.key
        self.home = home
        self.root = store_root(home, self.key)
        self.config = home / ".config"
        if self.root.resolve() != self.root or self.config.resolve() != self.config:
            raise SetupError("This store needs a private game and settings folder.")
        self.config.mkdir(mode=0o700, exist_ok=True)
        self.gog_auth = self.config / "streamarr-gog.json"
        self.command = [str(tool)]
        if self.key != "amazon":
            # Official Python zipapps. Ignore the user site and Python environment.
            self.command = [sys.executable, "-I", "-B", str(tool)]
        if self.key == "gog":
            self.command.extend(["--auth-config-path", str(self.gog_auth)])
        self.env = {
            **{
                name: value
                for name, value in os.environ.items()
                if not name.startswith("STREAMARR_LAUNCHER_")
            },
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(self.config),
            "BROWSER": "/bin/false",
            "WINEPREFIX": str(home / ".wine"),
        }
        for name in ("NILE_CONFIG_PATH", "LEGENDARY_CONFIG_PATH", "GOGDL_CONFIG_PATH"):
            self.env.pop(name, None)

    def _run(
        self,
        *args: str,
        secret: str | None = None,
        capture=False,
        timeout: int | None = 120,
    ) -> Any:
        command = [*self.command, *args]
        if self.key == "gog" and secret is not None:
            # gogdl accepts the one-time code only as an argument. Set the zipapp's
            # Python argv in the child so the code never appears in /proc/cmdline.
            command[3:3] = [
                "-c",
                "import runpy,sys;sys.argv=sys.argv[1:]+['--code='+sys.stdin.readline().strip()];"
                "runpy.run_path(sys.argv[0],run_name='__main__')",
            ]
        result = subprocess.run(
            command,
            env=self.env,
            cwd=self.home,
            input=(secret or "").encode() + (b"\n" if secret else b""),
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=True,
        )
        if capture:
            if len(result.stdout) > _MAX_JSON:
                raise SetupError(_UNAVAILABLE)
            return json.loads(result.stdout)
        return None

    def signed_in(self) -> bool:
        if self.key == "epic":
            user = self.config / "legendary/user.json"
            return user.is_file() and user.stat().st_size > 4
        if self.key == "gog":
            return self.gog_auth.is_file()
        status = self._run("auth", "--status", capture=True)
        return isinstance(status, dict) and status.get("LoggedIn") is True

    def _amazon_login(self) -> bool:
        # Keep Nile's verifier in the original process. The CLI pauses before
        # opening a browser, then takes a single redirect on standard input.
        with subprocess.Popen(
            [*self.command, "auth", "--login"],
            env=self.env,
            cwd=self.home,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as child:
            try:
                if (
                    child.stdout is None
                    or not select.select([child.stdout], [], [], 30)[0]
                ):
                    raise SetupError(store_auth.ERROR)
                line = child.stdout.readline(16384).decode()
                if not line.startswith("Login URL:"):
                    raise SetupError(store_auth.ERROR)
                result = store_auth.authorize(self.key, line.partition(":")[2].strip())
                if not result:
                    return False
                child.communicate(b"\n" + result.encode() + b"\n", timeout=120)
                if child.returncode:
                    raise SetupError(store_auth.ERROR)
            finally:
                if child.poll() is None:
                    child.kill()
        return True

    def sign_in(self) -> bool:
        if self.key == "amazon":
            if not self._amazon_login():
                return False
        else:
            code = store_auth.authorize(self.key, store_auth.LOGIN_PAGES[self.key])
            if not code:
                return False
            if self.key == "gog":
                token = self._run("auth", secret=code, capture=True)
                if not isinstance(token, dict) or not token.get("access_token"):
                    raise SetupError(store_auth.ERROR)
            else:
                self._run("auth", "--disable-webview", secret=code)
        if not self.signed_in():
            raise SetupError(store_auth.ERROR)
        return True

    def sign_out(self):
        if self.key == "gog":
            self.gog_auth.unlink(missing_ok=True)
        elif self.key == "epic":
            self._run("auth", "--delete")
        else:
            self._run("auth", "--logout")
        if self.signed_in():
            raise SetupError("Sign-out failed. Check the connection and try again.")

    def library(self) -> StoreListing:
        try:
            if self.key == "gog":
                credentials = self._run("auth", capture=True)
                if not isinstance(credentials, dict) or not credentials.get(
                    "access_token"
                ):
                    raise SetupError(_UNAVAILABLE)
                return _titles(
                    self.launcher, _gog_products(credentials["access_token"])
                )
            if self.key == "amazon":
                self._run("library", "sync")
                rows = self._run("library", "list", "--json", capture=True)
            else:
                rows = self._run("list-games", "--json", capture=True)
            if not isinstance(rows, list):
                raise SetupError(_UNAVAILABLE)
            return _titles(self.launcher, rows)
        except (
            ValueError,
            KeyError,
            TypeError,
            HTTPException,
            OSError,
            subprocess.SubprocessError,
        ) as exc:
            raise SetupError(_UNAVAILABLE) from exc

    def installed(self) -> dict[str, Installation]:
        return {row.ref: row for row in scan(self.launcher, self.home)}

    def install(self, game: Installation):
        if installation(self.launcher, game.kind, game.ref, game.title) != game:
            raise SetupError("Invalid store selection.")
        destination = self.root / game.ref
        if destination.resolve() != destination:
            raise SetupError("Select a private game directory.")
        self.root.mkdir(parents=True, exist_ok=True)
        if self.key == "epic":
            self._run(
                "-y",
                "install",
                game.ref,
                "--base-path",
                str(self.root),
                "--game-folder",
                game.ref,
                "--skip-dlcs",
                timeout=None,
            )
        elif self.key == "gog":
            self._run(
                "download",
                game.ref,
                "--platform",
                "windows",
                "--lang",
                "en",
                "--path",
                str(destination),
                "--skip-dlcs",
                timeout=None,
            )
        else:
            self._run("install", game.ref, "--path", str(destination), timeout=None)
        if game.ref not in self.installed():
            raise SetupError("Installation incomplete. Check free space and retry.")

    def play(self, ref: str):
        if ref not in self.installed():
            raise SetupError(_MISSING)
        command = ["launch", ref]
        if self.key == "gog":
            folder = gog_folder(self.home, ref)
            if not folder:
                raise SetupError(_MISSING)
            command = ["launch", str(folder), ref, "--platform", "windows"]
        self._run(
            *command,
            "--wine",
            str(wine.executable(self.env.get("STREAMARR_WINE_VERSION", wine.BUNDLED))),
            "--wine-prefix",
            self.env["WINEPREFIX"],
            timeout=None,
        )
