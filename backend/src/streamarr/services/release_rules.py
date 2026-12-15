"""One scoring path for interactive explanations and automatic selection."""

from datetime import datetime, UTC, timedelta


def evaluate(title, profile):
    folded = title.casefold()
    matches = []
    for rule in profile.formats:
        terms = [s.strip().casefold() for s in rule.contains.split("|") if s.strip()]
        if any(s in folded for s in terms):
            matches.append({"name": rule.name, "points": rule.points})
        elif rule.required:
            return matches, 0, "required: " + rule.name
    total = sum(r["points"] for r in matches)
    reason = (
        "format_minimum"
        if profile.minimum_score is not None and total < profile.minimum_score
        else None
    )
    return matches, total, reason


def ready_at(release, profile):
    if not profile.usenet_delay and not profile.torrent_delay:
        return None
    links = [x for x in release.links if not x.blacklisted_reason]
    if not links:
        return None
    minutes = min(delay(x, profile) for x in links)
    stamp = release.publish_date or release.created_at
    if not stamp or not minutes:
        return None
    when = stamp.replace(tzinfo=UTC) + timedelta(minutes=minutes)
    return when if when > datetime.now(UTC) else None


def delay(link, profile):
    return (
        profile.usenet_delay
        if link.link_type == "nzb"
        else profile.torrent_delay
        if link.link_type in ("torrent", "magnet")
        else 0
    )
