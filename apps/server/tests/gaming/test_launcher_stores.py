"""Store flow using generated metadata. Never open a live account or install real games."""

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from streamarr.integrations.launchers import store, store_auth, store_client
from streamarr.integrations.launchers.catalog import BY_KEY
from streamarr.integrations.launchers.install import SetupError
from streamarr.integrations.launchers.inventory import Installation
from streamarr.integrations.launchers.store_client import Store


def document(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


@pytest.fixture(params=["epic", "gog", "amazon"])
def client(request, tmp_path, monkeypatch):
    monkeypatch.delenv("STREAMARR_LAUNCHER_BINDING", raising=False)
    return Store(BY_KEY[request.param], tmp_path, tmp_path / "fake-tool")


def install_fixture(client, game):
    config = client.config
    folder = client.root / game.ref
    folder.mkdir(parents=True)
    if client.key == "epic":
        document(
            config / "legendary/installed.json",
            {
                game.ref: {
                    "app_name": game.ref,
                    "title": game.title,
                    "executable": r"bin\game.exe",
                    "install_path": str(folder),
                }
            },
        )
    elif client.key == "amazon":
        document(
            config / "nile/installed.json", [{"id": game.ref, "path": str(folder)}]
        )
        document(
            config / "nile/library.json",
            [{"product": {"id": game.ref, "title": game.title}}],
        )
        document(config / "nile/manifests" / game.ref, {"finished": True})
        document(folder / "fuel.json", {"Main": {"Command": "bin/game.exe"}})
    else:
        folder /= "Sample installation"
        document(config / "heroic_gogdl/manifests" / game.ref, {"finished": True})
        document(
            folder / f"goggame-{game.ref}.info",
            {
                "name": game.title,
                "gameId": game.ref,
                "playTasks": [{"isPrimary": True, "path": r"bin\game.exe"}],
            },
        )
    document(folder / "bin/game.exe", {"fake": True})
    return folder


@pytest.mark.parametrize("version", [None, "11.16-staging"])
def test_only_installed_games_can_be_played(client, version):
    if version:
        client.env["STREAMARR_WINE_VERSION"] = version
    game = Installation(client.key, "1234", "Test game")
    with patch.object(client, "_run") as run:
        with pytest.raises(SetupError, match="unavailable"):
            client.play(game.ref)
        run.assert_not_called()
        folder = install_fixture(client, game)
        assert client.installed() == {game.ref: game}
        client.play(game.ref)
        args = run.call_args.args
        assert args[0] == "launch" and game.ref in args
        assert args[-4:] == (
            "--wine",
            "/run/streamarr-packages/runtime/wine-11.16-staging-amd64/bin/wine"
            if version
            else "/usr/bin/wine",
            "--wine-prefix",
            str(client.home / ".wine"),
        )
        if client.key == "gog":
            assert args[1] == str(folder)
            (folder / ".gogdl-resume").touch()
        elif client.key == "epic":
            (folder / "bin/game.exe").unlink()
        else:
            (folder / "fuel.json").unlink()
        assert not client.installed()
        with pytest.raises(SetupError):
            client.play(game.ref)
        run.assert_called_once()


def test_never_offer_an_install_outside_own_store(client):
    game = Installation(client.key, "1234", "Test game")
    install_fixture(client, game)
    original = client.root / game.ref
    saved = client.home / "other-store"
    original.rename(saved)
    original.symlink_to(saved, target_is_directory=True)
    assert not client.installed()
    with patch.object(client, "_run") as run, pytest.raises(SetupError):
        client.install(game)
    run.assert_not_called()


def test_games_need_confirmation_before_install_and_incomplete_install_is_not_playable(
    client, monkeypatch
):
    game = Installation(client.key, "1234", "Test game")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with (
        patch.object(store, "_dialog", side_effect=["", "ok"]),
        patch.object(client, "_run") as run,
    ):
        store._install(client, game)
        run.assert_not_called()
        with pytest.raises(SetupError, match="incomplete"):
            store._install(client, game)
        assert game.ref in run.call_args.args and game.title not in run.call_args.args
        assert client.installed() == {}


@pytest.mark.parametrize(
    ("key", "rows"),
    [
        ("epic", [{"app_title": "B", "app_name": "102"}]),
        ("gog", [{"id": 102, "title": "B"}]),
        ("amazon", [{"product": {"id": "102", "title": "B"}}]),
    ],
)
def test_library_is_filtered_sorted_and_deduplicated(key, rows):
    items = store_client._titles(
        BY_KEY[key], rows + [None, {}, {"title": "bad", "id": "a/b"}] + rows
    )
    assert items.games == items.installable == [Installation(key, "102", "B")]
    assert items.partial


def test_gog_pagination_syncs_other_platforms_without_offering_install_or_redirecting_auth():
    opener = MagicMock()
    pages = [
        {
            "totalPages": 2,
            "products": [
                {"id": 1, "title": "Native", "worksOn": {"Windows": False}},
                {"id": 2, "title": "Second"},
            ],
        },
        {"totalPages": 2, "products": [{"id": 3, "title": "Third"}]},
    ]
    reply = opener.open.return_value.__enter__.return_value
    reply.read.side_effect = [json.dumps(p).encode() for p in pages]
    with patch.object(
        store_client.urllib.request, "build_opener", return_value=opener
    ) as opening:
        listing = store_client._titles(
            BY_KEY["gog"], store_client._gog_products("fixture")
        )
        assert [g.ref for g in listing.games] == ["1", "2", "3"]
        assert [g.ref for g in listing.installable] == ["2", "3"]
        assert not listing.partial
    assert isinstance(opening.call_args.args[-1], store_client._NoRedirect)
    assert opening.call_args.args[-1].redirect_request() is None
    assert [
        c.args[0].full_url.split("page=")[1] for c in opener.open.call_args_list
    ] == ["1", "2"]


def test_login_requires_an_exact_provider_return_and_discards_account_data():
    assert store_auth.response("gog", store_auth._GOG_REDIRECT + "?code=one") == "one"
    assert not store_auth.response(
        "gog", store_auth._GOG_REDIRECT + "?code=one&code=two"
    )
    assert not store_auth.response("gog", store_auth._GOG_REDIRECT + "?code=a%0A")
    assert not store_auth.response(
        "gog", "https://example.org/?next=" + store_auth._GOG_REDIRECT + "?code=a"
    )
    assert (
        store_auth.response(
            "epic", store_auth._EPIC_REDIRECT, b'{"authorizationCode":"once"}'
        )
        == "once"
    )
    assert not store_auth.response(
        "epic", store_auth._EPIC_REDIRECT, b'{"authorizationCode":[]}'
    )
    callback = store_auth._AMAZON_REDIRECT + "?openid.oa2.authorization_code=abc"
    assert store_auth.response("amazon", callback + "&other=private") == callback
    assert store_auth._callback("amazon", callback + "&other=private") == callback
    assert store_auth._callback("epic", ' {"authorizationCode":"once"} ') == "once"
    assert store_auth._callback("epic", "once") == "once"
    assert store_auth._callback("gog", store_auth._GOG_REDIRECT + "?code=abc") == "abc"
    for broken in ("", "https://[", "https://example.org/", "x" * 17000, "a b", "a\nb"):
        for key in ("gog", "amazon", "epic"):
            assert not store_auth._callback(key, broken)


@pytest.mark.parametrize("key", ["epic", "gog", "amazon"])
def test_login_opens_only_provider_urls_and_can_be_cancelled(key):
    url = (
        store_auth.LOGIN_PAGES.get(key)
        or "https://amazon.com/ap/signin?provider=fixture"
    )
    with patch.object(store_auth, "_open_sign_in", return_value=None) as prompt:
        assert store_auth.authorize(key, url) is None
        for wrong in (
            "https://gog.com.other.example/",
            "http://auth.gog.com",
            "https://auth.gog.com@other.example/",
            "https://auth.gog.com:8888/",
            "file:///test",
            "https://amazon.com/ap/signin/other",
        ):
            with pytest.raises(SetupError):
                store_auth.authorize(key, wrong)
        prompt.assert_called_once_with(key, url)


def test_one_time_code_is_never_passed_on_command_line(tmp_path):
    for key in ("gog", "epic"):
        tool = Store(BY_KEY[key], tmp_path, Path("/tool"))
        with patch.object(subprocess, "run") as run:
            tool._run("auth", secret="fixturecode")
            assert run.call_args.kwargs["input"] == b"fixturecode\n"
            assert "fixturecode" not in repr(run.call_args.args)
            assert run.call_args.kwargs["stderr"] == subprocess.DEVNULL
            assert run.call_args.kwargs["stdout"] == subprocess.DEVNULL


def test_a_conflicting_id_cannot_be_installed_even_if_first_name_repeats():
    a = {"id": 102, "title": "North"}
    b = {"id": 102, "title": "South"}
    other = {"id": 101, "title": "West"}
    items = store_client._titles(BY_KEY["gog"], [a, b, other, a])
    assert items.games == items.installable == [Installation("gog", "101", "West")]
    assert items.partial
