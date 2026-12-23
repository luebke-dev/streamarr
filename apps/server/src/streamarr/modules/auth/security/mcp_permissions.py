"""Optional capabilities of one MCP key. Catalog access is the fixed baseline."""

from enum import StrEnum


class McpPermission(StrEnum):
    ACTIVITY = "activity"
    CONTROL = "control"
    GROUPS = "groups"
    ORGANIZE = "organize"
    REQUESTS = "requests"
    DOWNLOADS = "downloads"
    GAMES = "games"
    GAME_IMAGES = "game_images"
    GAME_INPUT = "game_input"
    GAME_KEYBOARD_MOUSE = "game_keyboard_mouse"
