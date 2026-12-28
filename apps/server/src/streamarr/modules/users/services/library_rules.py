"""Build the same catalog decisions for SQL queries and individual reads."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.collections.services.favorite_scope import subtree
from streamarr.modules.libraries.types.categories import MEDIA_TYPE_TO_LIBRARY
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import UserPermissions
from streamarr.modules.users.schemas.library_rules import (
    ACCOUNT_SWITCHES,
    LibraryRules,
    RuleSource,
)
from streamarr.modules.users.services.library_time import effective_times
from streamarr.modules.users.services.library_usage import read_times


async def validate_titles(db: AsyncSession, rules: LibraryRules | None) -> None:
    if not rules:
        return
    selected = {
        (UUID(value), library)
        for library, rule in rules.items()
        for value in (*rule.allow, *rule.block)
    }
    if selected:
        rows = await db.execute(
            select(MediaItem.guid, MediaItem.media_type).where(
                MediaItem.guid.in_({guid for guid, _ in selected})
            )
        )
        actual = {(guid, MEDIA_TYPE_TO_LIBRARY.get(kind)) for guid, kind in rows}
        if actual != selected:
            raise HTTPException(422, "Choose existing titles in the selected library")


def sources_for(user: User, groups: UserPermissions, server: dict) -> list[RuleSource]:
    sources = list(groups.rule_sources)
    if server["parental_max_age"] is not None or server.get("library_rules"):
        sources.insert(
            0,
            RuleSource(
                server=True,
                parental_max_age=server["parental_max_age"],
                rules=server.get("library_rules") or {},
            ),
        )
    if user.parental_max_age is not None or user.library_rules:
        sources.append(
            RuleSource(
                parental_max_age=user.parental_max_age, rules=user.library_rules or {}
            )
        )
    return sources


def effective_age(sources: list[RuleSource]) -> int | None:
    cap = None
    personal = None
    group_ages = []
    for source in sources:
        if source.parental_max_age is None:
            continue
        if source.server:
            cap = source.parental_max_age
        elif source.individual:
            personal = source.parental_max_age
        else:
            group_ages.append(source.parental_max_age)
    if personal is None:
        personal = min(group_ages, default=None)
    return min((a for a in (cap, personal) if a is not None), default=None)


async def _descendants(db: AsyncSession, sources: list[RuleSource]):
    roots = {
        UUID(value)
        for source in sources
        for rule in source.rules.values()
        for value in (*rule.block, *rule.allow)
    }
    titles: dict[tuple[str, str], set[UUID]] = defaultdict(set)
    if roots:
        tree = subtree(MediaItem.guid.in_(roots))
        rows = await db.execute(
            select(tree.c.origin, tree.c.guid, MediaItem.media_type).join(
                MediaItem, MediaItem.guid == tree.c.guid
            )
        )
        for root, guid, kind in rows:
            if key := MEDIA_TYPE_TO_LIBRARY.get(kind):
                titles[key, str(root)].add(guid)
    return titles


async def title_decisions(
    db: AsyncSession, sources: list[RuleSource]
) -> tuple[dict, set[str]]:
    """An approval overrides age only. Denies and all applicable lists still apply."""
    titles = await _descendants(db, sources)
    allow: set[UUID] = set()
    server_allowed: set[UUID] = set()
    block: set[UUID] = set()
    only: dict[str, set[UUID]] = {}
    for source in sources:
        for name, rule in source.rules.items():
            approved = set().union(*(titles[name, guid] for guid in rule.allow))
            allow.update(approved)
            if source.server:
                server_allowed.update(approved)
            for guid in rule.block:
                block.update(titles[name, guid])
            if rule.only_allowed:
                only[name] = only[name] & approved if name in only else approved
    if not allow and not block and not only:
        return {}, set()
    cap = next((s.parental_max_age for s in sources if s.server), None)
    if cap is not None and (approved_here := allow - server_allowed):
        # A local exception may relax the local age only. Keep the SQL and
        # single-item paths on exactly the same set of eligible title IDs.
        from streamarr.shared.age_rating import age_filter_clause

        valid = await db.scalars(
            select(MediaItem.guid).where(
                MediaItem.guid.in_(approved_here), age_filter_clause(cap)
            )
        )
        allow = server_allowed.union(valid)
    return {
        "server_allow": server_allowed - block,
        "allow": allow - block,
        "block": block,
        "listed": set().union(*only.values()) - block,
    }, set(only)


def public_rules(sources: list[RuleSource]) -> dict[str, dict]:
    """Explain inheritance without exposing identifiers of hidden titles."""
    output: dict[str, dict] = {}
    for key in {key for source in sources for key in source.rules}:
        entries = [(s, s.rules[key]) for s in sources if key in s.rules]
        direct = any(s.individual and r.time is not None for s, r in entries)
        explicit = next((r.show_restricted for s, r in entries if s.individual), None)
        flags = [
            r.show_restricted
            for s, r in entries
            if s.group is not None and r.show_restricted is not None
        ]
        ceiling = next((r.show_restricted for s, r in entries if s.server), None)
        inherited = all(flags) if flags else ceiling is True
        visible = inherited if explicit is None else explicit
        output[key] = {
            "show_restricted": ceiling is not False and visible,
            "sources": [
                {
                    "group": source.group,
                    "server": source.server,
                    "time": rule.time.model_dump()
                    if rule.time is not None and (not direct or source.group is None)
                    else None,
                    "time_overridden": direct
                    and source.group is not None
                    and rule.time is not None,
                    "show_restricted": rule.show_restricted,
                    "only_allowed": rule.only_allowed,
                    "platform_count": len(rule.platforms)
                    if rule.platforms is not None
                    else None,
                    "allow_count": len(rule.allow),
                    "block_count": len(rule.block),
                }
                for source, rule in entries
            ],
        }
    return output


async def resolve_library_access(
    db: AsyncSession, user: User, groups: UserPermissions, server: dict
) -> dict:
    sources = sources_for(user, groups, server)
    rules, restricted = await title_decisions(db, sources)
    times = await read_times(db, user.guid, effective_times(sources), datetime.now(UTC))
    rights = {}
    origins = {}
    ceilings = []
    for right in ACCOUNT_SWITCHES:
        explicit = getattr(user, right)
        if server[right] is not True:
            rights[right] = False
            ceilings.append(right)
            continue
        rights[right] = getattr(groups, right) if explicit is None else explicit
        if explicit is None:
            origins[right] = groups.right_sources.get(right, [])
    if not rights["party_join"]:
        for name in ("party_create", "party_control"):
            rights[name] = False
            if "party_join" in ceilings:
                if name not in ceilings:
                    ceilings.append(name)
            elif "party_join" in origins:
                origins[name] = origins["party_join"]
            else:
                origins.pop(name, None)
    return {
        **rights,
        "right_sources": origins,
        "server_limits": ceilings,
        "server_age": server["parental_max_age"],
        "server_lists": [
            name
            for s in sources
            if s.server
            for name, rule in s.rules.items()
            if rule.only_allowed
        ],
        "parental_max_age": effective_age(sources),
        "rule_sources": sources,
        "title_rules": rules,
        "library_controls": public_rules(sources),
        "age_sources": [
            {"group": s.group, "age": s.parental_max_age, "server": s.server}
            for s in sources
            if s.parental_max_age is not None
        ],
        "restricted_libraries": restricted,
        "library_time": times,
    }
