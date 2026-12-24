"""Give console filters stable IDs without creating games, profiles or installations."""

import sqlalchemy as sa
from alembic import op

revision = "console001"
down_revision = "availability001"
branch_labels = None
depends_on = None

# Snapshot the list so an upgrade does not depend on a future runner catalog.
_LABELS = (
    "3DO",
    "Arcade",
    "Arduboy",
    "Atari 2600",
    "Atari 5200",
    "Atari 7800",
    "Atari Jaguar",
    "Atari Lynx",
    "ColecoVision",
    "Dreamcast",
    "Fairchild Channel F",
    "Game & Watch",
    "Game Boy",
    "Game Boy Advance",
    "Game Boy Color",
    "Game Gear",
    "GameCube",
    "Intellivision",
    "Magnavox Odyssey²",
    "Master System",
    "NES",
    "Neo Geo CD",
    "Neo Geo Pocket",
    "Neo Geo Pocket Color",
    "Nintendo 3DS",
    "Nintendo 64",
    "Nintendo DS",
    "Nintendo DSi",
    "Nintendo Switch",
    "Nintendo Switch 2",
    "PC",
    "PC Engine",
    "PC Engine CD",
    "PC-FX",
    "PlayStation",
    "PlayStation 2",
    "PlayStation 3",
    "PlayStation 4",
    "PlayStation 5",
    "PlayStation Portable",
    "PlayStation Vita",
    "Pokémon Mini",
    "Sega 32X",
    "Sega Genesis",
    "Sega Mega-CD",
    "Sega SG-1000",
    "Sega Saturn",
    "Super Nintendo",
    "SuperGrafx",
    "Vectrex",
    "Virtual Boy",
    "Watara Supervision",
    "Wii",
    "Wii U",
    "WonderSwan",
    "WonderSwan Color",
    "Xbox",
    "Xbox 360",
    "Xbox One",
    "Xbox Series X|S",
)


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO platform (name) VALUES (:name) ON CONFLICT (name) DO NOTHING"
        ),
        [{"name": name} for name in _LABELS],
    )


def downgrade() -> None:
    # Rows may have existed before the migration or have acquired game links.
    # Older builds can display these ordinary platform records.
    pass
