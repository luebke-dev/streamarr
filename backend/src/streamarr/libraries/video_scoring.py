"""Video weights shared by series and movies. Order in AUDIO determines precedence."""

from typing import Any

RESOLUTIONS = {
    "movies": {"4320p": 25, "2160p": 25, "1080p": 20, "720p": 10, "480p": 5},
    "shows": {"2160p": 25, "1080p": 22, "720p": 15, "480p": 8},
}
SOURCES = {
    "movies": {"bluray": 20, "remux": 20, "web-dl": 15, "webrip": 12, "hdtv": 8},
    "shows": {"bluray": 16, "remux": 16, "web-dl": 20, "webrip": 18, "hdtv": 12},
}
GROUPS = {
    "movies": "SPARKS DEFLATE TOMMY VYNDROS SIC DON CRUELTY SCENE ROVERS SURCODE FLUX NCMT".split(),
    "shows": "DEFLATE TOMMY FLUX NTB CAKES WELP SIGMA BTN CRUELTY HONE CMRG TMSF AVTOMAT ISSEYMIYAKE".split(),
}
BONUSES = {"hdr": 5, "dolby_vision": 5, "proper": 5, "repack": 3}


def video_score(
    kind: str, metadata: dict[str, Any], preferences: dict[str, Any] | None
) -> float | None:
    """Return None for a blocked group so later bonuses cannot re-enable it."""
    prefs = preferences or {}
    group = metadata.get("release_group", "").upper()
    if group and group in {g.upper() for g in prefs.get("blocked_groups", [])}:
        return None
    trusted = prefs.get("trusted_groups", []) if preferences else GROUPS[kind]
    shows = kind == "shows"

    def weight(field, key, defaults):
        if key not in defaults:
            return 0
        return prefs.get(field, {}).get(key, defaults[key])

    score = 0.0
    score += weight(
        "resolution", metadata.get("resolution", "").lower(), RESOLUTIONS[kind]
    )
    source = metadata.get("source", "").lower()
    if source in ("telesync", "telecine"):
        source = "cam"
    score += weight(
        "source", source, {**SOURCES[kind], "dvd": 5, "screener": 2, "cam": 1}
    )
    score += weight(
        "codec",
        metadata.get("video_codec", "").lower(),
        {"h265": 15, "av1": 15, "h264": 13 if shows else 12, "xvid": 5, "divx": 5},
    )
    score += _audio_score(metadata, prefs, shows)
    for name, default in BONUSES.items():
        if metadata.get("is_" + name):
            score += prefs.get(name + "_bonus", default)
    if not shows and metadata.get("is_remux"):
        score += prefs.get("remux_bonus", 3)
    if group and group in {g.upper() for g in trusted}:
        score += prefs.get("trusted_group_bonus", 5)
    return score


def _audio_score(metadata, prefs, shows):
    audio = {
        "truehd": 10,
        "dts-hd": 10,
        "atmos": 10,
        "dts": 8,
        "eac3": 7 if shows else 6,
        "ac3": 7 if shows else 6,
        "aac": 5 if shows else 4,
    }
    for key in audio:
        if key in metadata.get("audio_codecs", []):
            return prefs.get("audio", {}).get(key, audio[key])

    return 0
