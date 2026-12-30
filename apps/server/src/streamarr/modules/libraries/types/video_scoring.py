"""Video scoring uses the same defaults and wire keys as the admin settings."""

from typing import Any

from streamarr.modules.acquisition.schemas.scoring import VIDEO_SCORING_CONFIGS

_DEFAULTS = {
    kind: schema().model_dump(by_alias=True)
    for kind, schema in VIDEO_SCORING_CONFIGS.items()
}


def video_score(
    kind: str, metadata: dict[str, Any], preferences: dict[str, Any] | None
) -> float | None:
    """Return None for a blocked group so later bonuses cannot re-enable it."""
    prefs = preferences or {}
    defaults = _DEFAULTS[kind]
    group = (metadata.get("release_group") or "").upper()
    if group and group in {g.upper() for g in prefs.get("blocked_groups", [])}:
        return None

    def weight(field: str, key: str) -> float:
        if key not in defaults[field]:
            return 0
        return prefs.get(field, {}).get(key, defaults[field][key])

    source = (metadata.get("source") or "").lower()
    if source in ("telesync", "telecine"):
        source = "cam"
    score = weight("resolution", (metadata.get("resolution") or "").lower())
    score += weight("source", source)
    score += weight("codec", (metadata.get("video_codec") or "").lower())
    # AudioWeights declares the order of preference. Only the first match counts.
    codecs = metadata.get("audio_codecs") or []
    for key in defaults["audio"]:
        if key in codecs:
            score += weight("audio", key)
            break
    for name in ("hdr", "dolby_vision", "proper", "repack", "remux"):
        bonus = name + "_bonus"
        if bonus in defaults and metadata.get("is_" + name):
            score += prefs.get(bonus, defaults[bonus])
    trusted = prefs.get("trusted_groups", defaults["trusted_groups"])
    if group and group in {g.upper() for g in trusted}:
        score += prefs.get("trusted_group_bonus", defaults["trusted_group_bonus"])
    return score
