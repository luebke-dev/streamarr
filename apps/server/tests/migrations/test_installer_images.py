"""Upgrade old assistant settings without opting anyone into additional data sharing."""

import runpy
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from streamarr.modules.automation.models.assistant import AssistantSettings
from streamarr.modules.automation.schemas.assistant import AssistantConfig


@pytest.mark.parametrize(
    ("enabled", "shared", "automatic", "active"),
    [
        (True, True, True, True),
        (True, True, False, True),
        (False, True, True, False),
        (True, False, False, False),
        (True, None, False, False),
        (False, False, False, False),
    ],
)
def test_installer_frames_upgrade_and_downgrade(enabled, shared, automatic, active):
    migration = runpy.run_path(
        str(
            Path(__file__).parents[2]
            / "migrations/versions/assistant002_installer_images.py"
        )
    )
    settings = AssistantSettings.__table__
    options = {
        "enabled": enabled,
        "automatic": automatic,
        "model": "test",
        "max_steps": 7,
    }
    if shared is not None:
        options["share_screenshots"] = shared
    config = {
        "endpoint": "https://models.invalid/v1",
        "installation": options,
        "translation": {"model": "text", "enabled": True},
    }
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        settings.create(conn)
        migration["upgrade"]()
        assert conn.scalar(sa.select(settings.c.id)) is None
        conn.execute(
            settings.insert().values(
                id=1, config=config, credential="fixture", version=4
            )
        )
        migration["upgrade"]()
        row = conn.execute(sa.select(settings)).one()
        assert row.version == 5 and row.credential == "fixture"
        assert row.config["translation"] == config["translation"]
        assert row.config["endpoint"] == config["endpoint"]
        assert "share_screenshots" not in row.config["installation"]
        result = AssistantConfig.model_validate(row.config).installation
        assert result.model == "test" and result.max_steps == 7
        assert result.enabled is active
        assert result.automatic is (active and automatic)
        migration["downgrade"]()
        old = conn.execute(sa.select(settings)).one()
        assert old.version == 6 and old.credential == row.credential
        assert old.config["installation"]["share_screenshots"] is active
        migration["upgrade"]()
        assert conn.scalar(sa.select(settings.c.config)) == row.config
