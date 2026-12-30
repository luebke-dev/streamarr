"""Public settings and the admin forms use the same stored library preferences."""

from types import SimpleNamespace

import pytest

from streamarr.modules.acquisition.services.policy import instant, instant_categories
from streamarr.modules.libraries.types.categories import DOWNLOADABLE_CATEGORIES


@pytest.mark.parametrize("kind", DOWNLOADABLE_CATEGORIES)
async def test_on_demand_policy_is_shared_across_forms_and_catalog(
    kind, client, admin_headers, db_session
):
    library = kind.lower()
    settings = f"/api/settings/{library}"
    config = f"/api/libraries/{library}/config"
    key = "enable_on_demand_downloads"
    item = SimpleNamespace(media_type=kind)

    async def verify(expected):
        for route in (settings, config):
            response = await client.get(route, headers=admin_headers)
            assert response.status_code == 200, response.text
            assert response.json()[key] is expected, route
        assert await instant(db_session, item) is expected
        assert (kind in await instant_categories(db_session)) is expected

    await verify(True)
    for route, value in ((config, False), (settings, True)):
        response = await client.put(route, headers=admin_headers, json={key: value})
        assert response.status_code == 200, response.text
        await verify(value)


@pytest.mark.parametrize(
    "path", ["/", "../movies", "/library/../shows", "relative", "/bad\x00dir"]
)
async def test_both_settings_routes_require_an_absolute_library_directory(
    path, client, admin_headers
):
    for route in ("/api/libraries/movies/config", "/api/settings/movies"):
        response = await client.put(
            route, headers=admin_headers, json={"library_path": path}
        )
        assert response.status_code == 422, route


@pytest.mark.parametrize("kind", ["books", "music", "games"])
async def test_custom_simple_library_preview_renders_both_templates(
    kind, client, admin_headers
):
    folder, file = "Folder-{title}", "File-{title}"
    if kind == "books":
        folder = "{author}"
    for route, fields in (
        (f"/api/libraries/{kind}/preview-naming", {"folder": folder, "file": file}),
        (
            f"/api/settings/naming/{kind}/preview",
            {"folder_template": folder, "file_template": file},
        ),
    ):
        result = await client.post(route, headers=admin_headers, json=fields)
        assert result.status_code == 200, result.text
        names = result.json()
        assert names["file"].startswith("File-"), names
        if kind == "books":
            assert names["full_path"] == "Frank Herbert/File-Dune"
        else:
            assert names["folder"].startswith("Folder-")
            assert names["full_path"] == f"{names['folder']}/{names['file']}"
