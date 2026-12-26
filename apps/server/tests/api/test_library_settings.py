"""The admin editor must reflect the effective, per-library configuration."""

import pytest

from streamarr.modules.gaming.models.platform import Platform


async def test_game_platform_selection_round_trips_without_exposing_admin_settings(
    client, db_session, admin_headers, user_headers
):
    db_session.add_all([Platform(name="NES"), Platform(name="Nintendo 64")])
    await db_session.commit()
    url = "/api/libraries/games/config"
    platform_row = "/api/platforms?library_only=true"
    initial = await client.get(url, headers=admin_headers)
    assert initial.status_code == 200
    assert initial.json()["allowed_platforms"] == []
    selected = ["Nintendo 64"]
    updated = await client.put(
        url, json={"allowed_platforms": selected}, headers=admin_headers
    )
    assert updated.status_code == 200
    assert updated.json()["allowed_platforms"] == selected
    assert (await client.get(url, headers=admin_headers)).json()[
        "allowed_platforms"
    ] == selected
    assert (await client.get(url, headers=user_headers)).status_code == 403
    row = await client.get(platform_row, headers=user_headers)
    assert row.status_code == 200
    assert [item["name"] for item in row.json()] == selected
    assert "library_path" not in row.text
    # The full set stays available to edit the selection.
    all_platforms = await client.get("/api/platforms", headers=admin_headers)
    assert {item["name"] for item in all_platforms.json()} >= {"NES", "Nintendo 64"}
    await client.put(url, json={"allowed_platforms": []}, headers=admin_headers)
    cleared = await client.get(platform_row, headers=user_headers)
    assert cleared.json() == all_platforms.json()


@pytest.mark.parametrize("library", ["movies", "shows", "music", "games", "books"])
async def test_favorite_profile_editor_shows_saved_standard_when_inherited(
    client, admin_headers, library
):
    url = f"/api/libraries/quality-profiles/{library}"
    favorite = f"{url}?favorites=true"
    base = await client.get(url, headers=admin_headers)
    assert base.status_code == 200
    standard = {**base.json(), "minimum_score": 18, "upgrade_allowed": False}
    assert (
        await client.put(url, json=standard, headers=admin_headers)
    ).status_code == 200
    assert (await client.get(favorite, headers=admin_headers)).json() == standard
    override = {**standard, "minimum_score": 80}
    assert (
        await client.put(favorite, json=override, headers=admin_headers)
    ).status_code == 200
    assert (await client.get(favorite, headers=admin_headers)).json() == override
    assert (await client.get(url, headers=admin_headers)).json() == standard
    reset = await client.post(f"{url}/reset?favorites=true", headers=admin_headers)
    assert reset.status_code == 200
    assert (await client.get(favorite, headers=admin_headers)).json() == standard
