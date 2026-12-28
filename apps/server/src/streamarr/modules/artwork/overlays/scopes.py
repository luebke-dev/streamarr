"""One scope mapping for the overlay editor, player badges and artwork jobs."""

from streamarr.modules.artwork.models.overlay import OverlayMediaScope as Scope
from streamarr.modules.libraries.types.book_formats import is_audiobook_file
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaType

# The backstop handles cover-bearing rows. Episode and song artwork can also
# be rendered on request, with the same scope as their containing library.
COVER_TYPES = {
    Scope.MOVIE: ("MOVIES",),
    Scope.SHOW: ("SHOWS",),
    Scope.BOTH: ("MOVIES", "SHOWS"),
    Scope.MUSIC: ("ARTISTS", "ALBUMS", "SONGS"),
    Scope.GAME: ("GAMES",),
    Scope.BOOK: ("AUTHORS", "BOOKS"),
    Scope.AUDIOBOOK: ("BOOKS", "AUDIOBOOK_CHAPTERS"),
}

_LIBRARY_SCOPES = {
    "MOVIES": Scope.MOVIE,
    "SHOWS": Scope.SHOW,
    "GAMES": Scope.GAME,
    "MUSIC": Scope.MUSIC,
    "BOOKS": Scope.BOOK,
}


def overlay_scope(media_type, *, paths=(), metadata=None) -> Scope | None:
    scope = _LIBRARY_SCOPES.get(category_for(media_type) or "")
    if scope is Scope.BOOK and (
        media_type == MediaType.AUDIOBOOK_CHAPTERS
        or any(is_audiobook_file(path) for path in paths if path)
        or isinstance(metadata, dict)
        and (
            metadata.get("is_audiobook") is True
            or metadata.get("format") in ("audiobook", "mp3_audiobook")
        )
    ):
        return Scope.AUDIOBOOK
    return scope


def item_scope(item) -> Scope | None:
    return overlay_scope(
        item.media_type,
        paths=(file.file_path for file in vars(item).get("files") or ()),
        metadata=vars(item).get("extra_data"),
    )


def matching_scopes(scope: Scope) -> tuple[Scope, ...]:
    if scope in {Scope.MOVIE, Scope.SHOW}:
        return scope, Scope.BOTH
    return (scope,)
