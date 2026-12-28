"""Person service for managing actors, directors, and crew members."""

import logging
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import case, delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.infrastructure.messaging.broker import worker_task
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.models.person import MediaCast, Person
from streamarr.modules.media.schemas.person import MediaCastWithMedia, MediaItemBrief

logger = logging.getLogger(__name__)


_KEY_JOBS = {"Director", "Writer", "Screenplay", "Producer", "Executive Producer"}


def _credit_roles(credits: dict, max_cast: int, max_crew: int):
    for group, limit in (("cast", max_cast), ("crew", max_crew)):
        members = credits.get(group)
        if not isinstance(members, list):
            continue
        count = 0
        for member in members:
            if count >= limit:
                break
            if (
                not isinstance(member, dict)
                or type(member.get("id")) is not int
                or member["id"] <= 0
            ):
                continue
            if group == "cast":
                roles = member.get("roles") or []
                character = member.get("character")
                if (
                    not character
                    and isinstance(roles, list)
                    and roles
                    and isinstance(roles[0], dict)
                ):
                    character = roles[0].get("character")
                yield (
                    member,
                    {
                        "character": character,
                        "department": "Acting",
                        "job": "Actor",
                        "cast_order": member.get("order", count),
                    },
                )
            else:
                job = member.get("job")
                if not job:
                    job = next(
                        (
                            row.get("job")
                            for row in member.get("jobs") or []
                            if isinstance(row, dict) and row.get("job") in _KEY_JOBS
                        ),
                        None,
                    )
                if job not in _KEY_JOBS:
                    continue
                yield (
                    member,
                    {
                        "department": member.get("department"),
                        "job": job,
                        "cast_order": 1000 + count,
                    },
                )
            count += 1


class PersonService:
    """Service for person and cast management."""

    def __init__(self, db: AsyncSession):
        self.db = db

    # ==================== Person CRUD ====================

    async def get_by_id(self, guid: uuid.UUID) -> Person | None:
        """Get a person by GUID."""
        result = await self.db.execute(select(Person).where(Person.guid == guid))
        return result.scalars().first()

    async def get_by_tmdb_id(self, tmdb_id: int) -> Person | None:
        """Get a person by TMDB ID."""
        result = await self.db.execute(select(Person).where(Person.tmdb_id == tmdb_id))
        return result.scalars().first()

    async def get_or_create(
        self,
        tmdb_id: int,
        name: str,
        profile_path: str | None = None,
        known_for_department: str | None = None,
    ) -> Person:
        people = await self._people_by_tmdb_id(
            {
                tmdb_id: {
                    "name": name,
                    "profile_path": profile_path,
                    "known_for_department": known_for_department,
                }
            }
        )
        return people[tmdb_id]

    async def _people_by_tmdb_id(self, members: dict[int, dict]) -> dict[int, Person]:
        """Resolve a title's people together, including concurrent imports."""
        # Always acquire unique index entries in the same order. A conflict
        # on one person must not roll back the other roles or the title.
        rows = [
            {
                "tmdb_id": person_id,
                "name": member.get("name") or "Unknown",
                "profile_path": member.get("profile_path"),
                "known_for_department": member.get("known_for_department"),
            }
            for person_id, member in sorted(members.items())
        ]
        await self.db.execute(
            insert(Person)
            .values(rows)
            .on_conflict_do_nothing(index_elements=[Person.tmdb_id])
        )
        result = await self.db.scalars(
            select(Person).where(Person.tmdb_id.in_(members.keys()))
        )
        people = {person.tmdb_id: person for person in result}
        for person_id, person in people.items():
            path = members[person_id].get("profile_path")
            if path and person.profile_path != path:
                person.profile_path = path
        await self.db.flush()
        return people

    async def search(self, query: str, limit: int = 20) -> list[Person]:
        """Search for persons by name."""
        query = query.strip()
        if not query:
            return []
        result = await self.db.execute(
            select(Person)
            .where(Person.name.icontains(query, autoescape=True))
            .order_by(
                case(
                    (func.lower(Person.name) == func.lower(query), 0),
                    (Person.name.istartswith(query, autoescape=True), 1),
                    else_=2,
                ),
                Person.name,
                Person.guid,
            )
            .limit(limit)
        )
        return list(result.scalars().all())

    async def update_person_details(
        self,
        person: Person,
        details: dict[str, Any],
    ) -> Person:
        """Update person with detailed metadata from TMDB."""
        if details.get("biography"):
            person.biography = details["biography"]
        if details.get("profile_path"):
            person.profile_path = details["profile_path"]
        if details.get("known_for_department"):
            person.known_for_department = details["known_for_department"]
        if details.get("place_of_birth"):
            person.place_of_birth = details["place_of_birth"]
        if details.get("homepage"):
            person.homepage = details["homepage"]

        # Parse dates
        for field in ("birthday", "deathday"):
            date_str = details.get(field)
            if date_str:
                try:
                    setattr(person, field, date.fromisoformat(date_str))
                except (ValueError, TypeError):
                    logger.debug(
                        "Skipping invalid date string %r for person field %s",
                        date_str,
                        field,
                    )

        person.metadata_imported = True
        person.metadata_imported_at = datetime.now(UTC)
        await self.db.flush()
        return person

    # ==================== Cast Management ====================

    async def add_cast(
        self,
        media_item_guid: uuid.UUID,
        person_guid: uuid.UUID,
        character: str | None = None,
        department: str | None = None,
        job: str | None = None,
        cast_order: int | None = None,
    ) -> MediaCast:
        """Add a cast entry linking a person to a media item."""
        cast_entry = MediaCast(
            guid=uuid.uuid4(),
            media_item_guid=media_item_guid,
            person_guid=person_guid,
            character=character,
            department=department,
            job=job,
            cast_order=cast_order,
        )
        self.db.add(cast_entry)
        await self.db.flush()
        return cast_entry

    async def get_cast_for_media(
        self, media_item_guid: uuid.UUID, limit: int = 50
    ) -> list[MediaCast]:
        """Get all cast entries for a media item, ordered by cast_order."""
        result = await self.db.execute(
            select(MediaCast)
            .options(selectinload(MediaCast.person))
            .where(MediaCast.media_item_guid == media_item_guid)
            .order_by(MediaCast.cast_order.asc().nullslast())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_media_for_person(self, person_guid: uuid.UUID) -> list[MediaCast]:
        """Get all media items a person has been cast in, with media_item eager-loaded."""
        result = await self.db.execute(
            select(MediaCast)
            .options(selectinload(MediaCast.media_item))
            .where(MediaCast.person_guid == person_guid)
            .order_by(MediaCast.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_person_credits(
        self, person_guid: uuid.UUID
    ) -> list[MediaCastWithMedia]:
        """Get all media credits for a person, mapped to response schemas."""
        cast_entries = await self.get_media_for_person(person_guid)

        results = []
        for c in cast_entries:
            media_item_brief = None
            if c.media_item:
                media_type_value = (
                    c.media_item.media_type.value
                    if hasattr(c.media_item.media_type, "value")
                    else str(c.media_item.media_type)
                )
                media_item_brief = MediaItemBrief(
                    guid=c.media_item.guid,
                    title=c.media_item.title,
                    media_type=media_type_value,
                    poster_path=c.media_item.poster_path,
                    backdrop_path=c.media_item.backdrop_path,
                    release_date=c.media_item.release_date,
                )

            results.append(
                MediaCastWithMedia(
                    guid=c.guid,
                    media_item_guid=c.media_item_guid,
                    person_guid=c.person_guid,
                    character=c.character,
                    department=c.department,
                    job=c.job,
                    cast_order=c.cast_order,
                    created_at=c.created_at,
                    media_item=media_item_brief,
                )
            )

        return results

    async def store_cast(
        self, item: MediaItem, credits: dict | None, *, replace: bool = False
    ) -> int:
        """Fill a missing cast, or replace it for an explicit metadata refresh."""
        if item.parent_guid or item.media_type not in (
            MediaType.MOVIES,
            MediaType.SHOWS,
        ):
            return 0
        if "cast" in ((item.extra_data or {}).get("locked_fields") or ()):
            return 0
        if not isinstance(credits, dict) or not (
            credits.get("cast") or credits.get("crew")
        ):
            return 0
        if not replace and await self.db.scalar(
            select(MediaCast.guid)
            .where(MediaCast.media_item_guid == item.guid)
            .limit(1)
        ):
            return 0
        entries = await self.import_cast_from_tmdb(item.guid, credits, replace=replace)
        if entries:
            item.updated_at = datetime.now(UTC)
        return len(entries)

    async def import_cast_from_tmdb(
        self,
        media_item_guid: uuid.UUID,
        credits_data: dict[str, Any],
        max_cast: int = 25,
        max_crew: int = 10,
        *,
        replace: bool = False,
    ) -> list[MediaCast]:
        """Import movie credits and aggregate TV credits in one transaction."""
        members: dict[int, dict] = {}
        roles = []
        for member, role in _credit_roles(credits_data, max_cast, max_crew):
            members.setdefault(member["id"], member)
            roles.append((member["id"], role))
        if not roles:
            return []
        people = await self._people_by_tmdb_id(members)
        entries = [
            MediaCast(
                media_item_guid=media_item_guid,
                person_guid=people[person_id].guid,
                **role,
            )
            for person_id, role in roles
        ]
        if replace:
            await self.db.execute(
                delete(MediaCast).where(MediaCast.media_item_guid == media_item_guid)
            )
        self.db.add_all(entries)
        await self.db.flush()
        return entries

    # ==================== Filmography Import ====================

    async def import_person_filmography(
        self,
        person: Person,
        tmdb_api_key: str,
        max_credits: int = 50,
    ) -> dict[str, int]:
        """
        Import a person's full filmography from TMDB.

        Fetches person details (biography, etc.) and their combined credits,
        then dispatches background import tasks for each movie/show not yet
        in the database.

        Returns:
            Dict with counts: {"details_updated", "movies_queued", "shows_queued", "already_exists"}
        """
        from streamarr.integrations.tmdb.provider import TMDB
        from streamarr.modules.media.models.media import MediaExternalId

        if not person.tmdb_id:
            logger.warning(
                "Cannot import filmography for person without tmdb_id: %s", person.guid
            )
            return {
                "details_updated": 0,
                "movies_queued": 0,
                "shows_queued": 0,
                "already_exists": 0,
            }

        tmdb = TMDB(api_key=tmdb_api_key)
        stats = {
            "details_updated": 0,
            "movies_queued": 0,
            "shows_queued": 0,
            "already_exists": 0,
        }

        try:
            # Step 1: Fetch and update person details
            details = await tmdb.get_person_details(str(person.tmdb_id))
            if details:
                await self.update_person_details(person, details)
                stats["details_updated"] = 1
                logger.info(
                    "Updated details for person %s (%s)", person.name, person.tmdb_id
                )

            # Step 2: Fetch combined credits
            credits = await tmdb.get_person_combined_credits(str(person.tmdb_id))
            if not credits:
                logger.warning("No credits found for person %s", person.name)
                await self.db.commit()
                return stats

            # A film and a series can share a TMDB number in combined credits.
            kinds = {"movie": MediaType.MOVIES, "tv": MediaType.SHOWS}
            by_title = {}
            for entry in credits.get("cast", []) + credits.get("crew", []):
                tmdb_id = entry.get("id")
                kind = kinds.get(entry.get("media_type"))
                if not tmdb_id or not kind:
                    continue
                by_title.setdefault((kind, str(tmdb_id)), entry)

            # Sort by popularity/vote_count to get most notable credits first
            keys = sorted(
                by_title,
                key=lambda key: by_title[key].get("vote_count", 0),
                reverse=True,
            )[:max_credits]

            # Step 3: Check which credits already exist in DB
            existing_tmdb_ids_result = await self.db.execute(
                select(MediaExternalId.media_type, MediaExternalId.external_id)
                .where(MediaExternalId.provider == "tmdb")
                .where(
                    tuple_(MediaExternalId.media_type, MediaExternalId.external_id).in_(
                        keys
                    )
                )
            )
            existing_tmdb_ids = set(existing_tmdb_ids_result.tuples().all())

            # Step 4: Check which library types are enabled
            from streamarr.modules.libraries.services.library import LibraryService

            library_service = LibraryService(self.db)
            movies_library = await library_service.get_library_by_type("MOVIES")
            shows_library = await library_service.get_library_by_type("SHOWS")

            # Step 5: Dispatch import tasks for new credits
            for key in keys:
                if key in existing_tmdb_ids:
                    stats["already_exists"] += 1
                    continue

                tmdb_id = by_title[key]["id"]
                if key[0] == MediaType.MOVIES and movies_library:
                    await worker_task("import_movie").kiq(tmdb_id)
                    stats["movies_queued"] += 1
                elif key[0] == MediaType.SHOWS and shows_library:
                    await worker_task("import_show").kiq(tmdb_id)
                    stats["shows_queued"] += 1

            await self.db.commit()

            logger.info(
                "Filmography import for %s: %d movies queued, %d shows queued, %d already exist",
                person.name,
                stats["movies_queued"],
                stats["shows_queued"],
                stats["already_exists"],
            )
            return stats

        except Exception:
            logger.exception("Failed to import filmography for person %s", person.name)
            raise
        finally:
            await tmdb.close()
