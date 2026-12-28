"""Merge settings written by launcher acknowledgements, clients and ROM selection."""

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.users.models.user import User


async def update_gaming_preferences(
    db: AsyncSession, user: User, changes: dict
) -> User:
    # Read the latest JSON while holding the row lock. Other clients can update
    # their layout or select a ROM for a different title at the same time.
    await db.refresh(user, ["gaming_preferences"], with_for_update=True)
    current = user.gaming_preferences or {}
    merged = {**current, **changes}
    if "launcher_acknowledgements" in changes:
        merged["launcher_acknowledgements"] = sorted(
            set(current.get("launcher_acknowledgements", ()))
            | set(changes["launcher_acknowledgements"])
        )
    if "rom_selections" in changes:
        merged["rom_selections"] = {
            **(current.get("rom_selections") or {}),
            **changes["rom_selections"],
        }
    user.gaming_preferences = merged
    await db.commit()
    return user
