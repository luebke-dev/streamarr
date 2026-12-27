"""External browser sign-in for the three command-line stores.

Only the provider's final response is passed to the store tool. Nothing in
this module is exposed to the API, the inventory report or the game logs.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import sysconfig
from importlib import import_module
from urllib.parse import parse_qs, urlencode, urlsplit

from .install import SetupError

_EPIC_REDIRECT = "https://www.epicgames.com/id/api/redirect"
_EPIC_OAUTH = (
    _EPIC_REDIRECT + "?clientId=34a02cf8f4414e29b15921876da36f9a&responseType=code"
)
_GOG_REDIRECT = "https://embed.gog.com/on_login_success"
LOGIN_PAGES = {
    "epic": "https://www.epicgames.com/id/login?"
    + urlencode({"redirectUrl": _EPIC_OAUTH}),
    "gog": "https://auth.gog.com/auth?"
    + urlencode(
        {
            "client_id": "46899977096215655",
            "redirect_uri": _GOG_REDIRECT + "?origin=client",
            "response_type": "code",
            "layout": "client2",
        }
    ),
}
_AMAZON_SIGN_IN = "https://amazon.com/ap/signin"
_AMAZON_REDIRECT = "https://www.amazon.com/"
ERROR = "Sign-in failed. Close the store and try again."


def _matches(url: str, expected: str) -> bool:
    target, origin = urlsplit(url), urlsplit(expected)
    return (
        target.scheme == "https"
        and target.netloc == origin.netloc
        and (target.path or "/") == origin.path
        and not target.fragment
        and url.isascii()
        and url.isprintable()
        and len(url) <= 16384
    )


def response(key: str, url: str, body: bytes = b"") -> str | None:
    """Accept an exact callback, never a matching string in a query or subdomain."""
    if key == "epic" and _matches(url, _EPIC_REDIRECT):
        if not body or len(body) > 16384:
            return None
        try:
            data = json.loads(body)
        except ValueError:
            return None
        code = data.get("authorizationCode") if isinstance(data, dict) else None
    elif key == "gog" and _matches(url, _GOG_REDIRECT):
        codes = parse_qs(urlsplit(url).query).get("code", [])
        code = codes[0] if len(codes) == 1 else None
    elif key == "amazon" and _matches(url, _AMAZON_REDIRECT):
        codes = parse_qs(urlsplit(url).query).get("openid.oa2.authorization_code", [])
        if len(codes) == 1 and codes[0].isascii() and codes[0].isprintable():
            # Nile consumes a redirect URL. Discard all unrelated account fields.
            return (
                _AMAZON_REDIRECT
                + "?"
                + urlencode({"openid.oa2.authorization_code": codes[0]})
            )
        return None
    else:
        return None
    return (
        code
        if isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9._~-]{1,2048}", code)
        else None
    )


def _callback(key: str, text: str) -> str | None:
    """Parse only the store's return, never arbitrary browser contents."""
    if len(text) > 16384:
        return None
    text = text.strip()
    if not text or not text.isascii():
        return None
    if key == "epic":
        if not text.startswith("{"):
            text = json.dumps({"authorizationCode": text})
        return response(key, _EPIC_REDIRECT, text.encode())
    try:
        return response(key, text)
    except ValueError:
        # A partial paste may not be a valid URL.
        return None


def authorize(key: str, url: str) -> str | None:
    if key == "amazon":
        if not _matches(url, _AMAZON_SIGN_IN):
            raise SetupError(ERROR)
    elif not url or url != LOGIN_PAGES.get(key):
        raise SetupError(ERROR)
    return _open_sign_in(key, url)


def _qr(url: str, maximum: int):
    # Only encode the provider sign-in URL. No callback, account or game token.
    pixbuf = import_module("gi.repository.GdkPixbuf")
    try:
        result = subprocess.run(
            ["/usr/bin/qrencode", "-l", "M", "-t", "ASCII", "-o", "-"],
            input=url.encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None  # The player can still copy the link.
    # qrencode emits two characters per module. Expand this local matrix
    # directly, without invoking an external image decoder in the container.
    rows = result.stdout.splitlines()
    width = len(rows)
    if not 1 <= width <= 185 or any(len(row) != 2 * width for row in rows):
        return None
    glib = import_module("gi.repository.GLib")
    pixels = b"".join(
        b"\x00" * 3 if ch == 35 else b"\xff" * 3 for row in rows for ch in row[::2]
    )
    code = pixbuf.Pixbuf.new_from_bytes(
        glib.Bytes.new(pixels), pixbuf.Colorspace.RGB, False, 8, width, width, 3 * width
    )
    size = width * max(1, maximum // width)
    return code.scale_simple(size, size, pixbuf.InterpType.NEAREST)


def _open_sign_in(key: str, url: str) -> str | None:
    # The runner starts with -I -S. Only import the distribution's GTK bindings.
    site = sysconfig.get_path("platlib")
    if site not in sys.path:
        sys.path.append(site)
    try:
        gi = import_module("gi")
        gi.require_version("Gtk", "3.0")
        gtk = import_module("gi.repository.Gtk")
    except (ImportError, ValueError) as exc:
        raise SetupError("Update the Wine runner to enable store sign-in.") from exc

    title = {"epic": "Epic Games", "gog": "GOG", "amazon": "Amazon Games"}[key]
    dialog = gtk.Dialog(title=f"Sign in to {title}")
    dialog.set_default_size(580, -1)
    dialog.add_button("Cancel", gtk.ResponseType.CANCEL)
    dialog.add_button("Continue", gtk.ResponseType.OK)
    dialog.set_default_response(gtk.ResponseType.OK)
    box = dialog.get_content_area()
    box.set_spacing(12)
    box.set_border_width(18)
    box.add(gtk.Label(label=f"Sign in to {title} in your own browser."))
    code = _qr(
        url, max(140, min(400, int(os.getenv("GAMESCOPE_HEIGHT") or "720") - 280))
    )
    if code:
        box.add(gtk.Image.new_from_pixbuf(code))
    address = gtk.Entry()
    address.set_editable(False)
    address.set_text(url)
    box.add(address)
    prompt = (
        "Enter the authorizationCode value or paste the returned JSON."
        if key == "epic"
        else "Paste the complete return URL from your browser’s address bar."
    )
    box.add(
        gtk.Label(label=prompt + "\nNever enter your password or two-factor code here.")
    )
    entry = gtk.Entry()
    entry.set_visibility(False)
    entry.set_max_length(16385)
    entry.set_activates_default(True)
    box.add(entry)
    error = gtk.Label()
    box.add(error)
    dialog.show_all()
    entry.grab_focus()
    try:
        while dialog.run() == gtk.ResponseType.OK:
            result = _callback(key, entry.get_text())
            entry.set_text("")
            if result:
                return result
            error.set_text(
                "Invalid response. Check the store and copy the full result."
            )
            entry.grab_focus()
        return None
    finally:
        entry.set_text("")
        dialog.destroy()
