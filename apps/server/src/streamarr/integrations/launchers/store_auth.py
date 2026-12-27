"""Interactive, ephemeral sign-in inside the player's own runner.

Only the provider's final response is passed to the store tool. Nothing in
this module is exposed to the API, the inventory report or the game logs.
"""

from __future__ import annotations

import json
import re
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


def _trusted_page(key: str, url: str) -> bool:
    """An embedded sign-in page is not a general-purpose browser."""
    domains = {"amazon": "amazon.com", "epic": "epicgames.com", "gog": "gog.com"}
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (
            parsed.scheme != "https"
            or parsed.port not in (443, None)
            or parsed.username is not None
        ):
            return False
    except ValueError:
        return False
    return key in domains and any(
        host == root or host.endswith("." + root)
        for root in (
            domains[key],
            "challenges.cloudflare.com",
            "hcaptcha.com",
            "recaptcha.net",
        )
    )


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
        if len(codes) == 1 and codes[0].isprintable():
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


def _browser():
    # The agent starts with -I -S, including in the base and inventory images.
    # Load only the distro's bindings when opening a store sign-in page.
    site = sysconfig.get_path("platlib")
    if site not in sys.path:
        sys.path.append(site)
    gi = import_module("gi")
    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    return import_module("gi.repository.Gtk"), import_module("gi.repository.WebKit2")


def authorize(key: str, url: str) -> str | None:
    if key == "amazon":
        if not _matches(url, _AMAZON_SIGN_IN):
            raise SetupError(ERROR)
    elif not url or url != LOGIN_PAGES.get(key):
        raise SetupError(ERROR)
    return _open_sign_in(key, url)


def _open_sign_in(key: str, url: str) -> str | None:
    try:
        gtk, webkit = _browser()
    except (ImportError, ValueError) as exc:
        raise SetupError("Update the Wine runner to enable store sign-in.") from exc

    result = None
    window = gtk.Window(title="Streamarr")
    window.set_default_size(1100, 780)
    window.set_decorated(False)
    layout = gtk.Box(orientation=gtk.Orientation.VERTICAL)
    window.add(layout)
    header = gtk.Box(spacing=8, margin=8)
    bar = gtk.Label(label=urlsplit(url).netloc, xalign=0)
    cancel = gtk.Button.new_with_label("Cancel")
    cancel.connect("clicked", lambda *_: window.destroy())
    header.pack_start(bar, True, True, 8)
    header.pack_end(cancel, False, False, 8)
    layout.pack_start(header, False, False, 0)
    context = webkit.WebContext.new_ephemeral()
    context.set_sandbox_enabled(True)
    view = webkit.WebView.new_with_context(context)
    layout.pack_start(view, True, True, 0)

    def complete(value):
        nonlocal result
        result = value
        window.destroy()

    def navigation(_view, decision, kind):
        if kind != webkit.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        target = decision.get_navigation_action().get_request().get_uri()
        if not _trusted_page(key, target):
            decision.ignore()
            return True
        value = response(key, target)
        if value:
            decision.ignore()
            complete(value)
            return True
        bar.set_text(urlsplit(target).hostname or "")
        return False

    def read_response(resource, task):
        try:
            value = response(key, resource.get_uri(), resource.get_data_finish(task))
        except Exception:
            value = None
        if not value:
            raise_sign_in_error()
            return
        complete(value)

    def loaded(page, state):
        if key == "epic" and state == webkit.LoadEvent.FINISHED:
            resource = page.get_main_resource()
            if resource and _matches(resource.get_uri(), _EPIC_REDIRECT):
                resource.get_data(None, read_response)

    failed = False

    def raise_sign_in_error(*_):
        nonlocal failed
        failed = True
        window.destroy()

    view.connect("decide-policy", navigation)
    view.connect("load-changed", loaded)
    view.connect("load-failed", lambda *args: raise_sign_in_error() or True)
    view.connect("permission-request", lambda _view, request: request.deny() or True)
    context.connect("download-started", lambda _context, download: download.cancel())
    view.connect("web-process-terminated", raise_sign_in_error)
    window.connect("destroy", lambda *_: gtk.main_quit())
    window.show_all()
    view.load_uri(url)
    gtk.main()
    if failed:
        raise SetupError(ERROR)
    return result
