"""One configuration per library for onboarding, admin edits and playback."""

from types import SimpleNamespace

import pytest

from streamarr.modules.acquisition.services.policy import instant, instant_categories
from streamarr.modules.libraries.types.categories import DOWNLOADABLE_CATEGORIES


@pytest.mark.parametrize("kind", DOWNLOADABLE_CATEGORIES)
async def test_on_demand_policy_is_shared_across_forms_and_catalog(
    kind, client, admin_headers, db_session
):
    config = f"/api/libraries/{kind.lower()}/config"
    key = "enable_on_demand_downloads"
    item = SimpleNamespace(media_type=kind)

    async def verify(expected):
        response = await client.get(config, headers=admin_headers)
        assert response.status_code == 200, response.text
        assert response.json()[key] is expected
        assert await instant(db_session, item) is expected
        assert (kind in await instant_categories(db_session)) is expected

    await verify(True)
    for value in (False, True):
        response = await client.put(config, headers=admin_headers, json={key: value})
        assert response.status_code == 200, response.text
        await verify(value)


@pytest.mark.parametrize("kind", DOWNLOADABLE_CATEGORIES)
async def test_library_configuration_and_preview_require_admin(
    kind, client, user_headers
):
    prefix = f"/api/libraries/{kind.lower()}"
    for headers, status in (({}, 401), (user_headers, 403)):
        assert (
            await client.get(f"{prefix}/config", headers=headers)
        ).status_code == status
        for send, path in [(client.put, "config"), (client.post, "preview-naming")]:
            result = await send(f"{prefix}/{path}", headers=headers, json={})
            assert result.status_code == status, result.text


@pytest.mark.parametrize("kind", DOWNLOADABLE_CATEGORIES)
async def test_library_partial_updates_preserve_other_choices_and_naming(
    kind, client, admin_headers
):
    library = kind.lower()
    config = f"/api/libraries/{library}/config"
    data = (await client.get(config, headers=admin_headers)).json()
    defaults = data["naming"]["schema"]["defaults"]
    names = {name: f"Example-{template}" for name, template in defaults.items()}
    path = f"/library/sample/{library}"
    result = await client.put(
        config, headers=admin_headers, json={"library_path": path, "naming": names}
    )
    assert result.status_code == 200, result.text
    for enabled in (True, False):
        result = await client.put(
            config, headers=admin_headers, json={"enable_library": enabled}
        )
        assert result.status_code == 200, result.text
        saved = (await client.get(config, headers=admin_headers)).json()
        assert saved["enable_library"] is enabled
        assert saved["library_path"] == path
        assert names.items() <= saved["naming"]["current"].items()
    preview = await client.post(
        f"/api/libraries/{library}/preview-naming", headers=admin_headers, json=names
    )
    assert preview.status_code == 200, preview.text
    rendered = preview.json()
    assert rendered["folder"].startswith("Example-")
    assert rendered["file"].startswith("Example-")
    parts = [rendered["folder"]]
    if kind == "SHOWS":
        assert rendered["season_folder"].startswith("Example-")
        parts.append(rendered["season_folder"])
    suffix = ".mkv" if kind in {"MOVIES", "SHOWS"} else ""
    parts.append(rendered["file"] + suffix)
    assert rendered["full_path"] == "/".join(parts)


@pytest.mark.parametrize(
    "path", ["/", "../movies", "/library/../shows", "relative", "/bad\x00dir"]
)
async def test_library_requires_an_absolute_directory(path, client, admin_headers):
    response = await client.put(
        "/api/libraries/movies/config",
        headers=admin_headers,
        json={"library_path": path},
    )
    assert response.status_code == 422


async def test_library_settings_are_isolated(client, admin_headers):
    for kind in ("movies", "shows"):
        result = await client.put(
            f"/api/libraries/{kind}/config",
            headers=admin_headers,
            json={"library_path": f"/mnt/{kind}"},
        )
        assert result.status_code == 200
    for kind in ("movies", "shows"):
        result = await client.get(
            f"/api/libraries/{kind}/config", headers=admin_headers
        )
        assert result.json()["library_path"] == f"/mnt/{kind}"


async def test_partial_naming_updates_preserve_other_templates_and_options(
    client, admin_headers
):
    config = "/api/libraries/shows/config"
    updates = (
        {
            "episode_file": "Example {episode_title}",
            "replace_illegal_characters": False,
        },
        {"season_folder": "S{season_number_2}"},
    )
    for fields in updates:
        response = await client.put(
            config, headers=admin_headers, json={"naming": fields}
        )
        assert response.status_code == 200
    current = (await client.get(config, headers=admin_headers)).json()["naming"][
        "current"
    ]
    assert current["season_folder"] == "S{season_number_2}"
    assert current["episode_file"] == "Example {episode_title}"
    assert current["replace_illegal_characters"] is False
