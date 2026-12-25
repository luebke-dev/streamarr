# Streamarr server

The FastAPI REST API and background worker power Streamarr’s media library, playback and automation.

## Stack

- **Python 3.13+** with FastAPI and async/await throughout
- **PostgreSQL** (asyncpg) — primary database
- **Redis** — task queue, caching, WebSocket pub/sub
- **Taskiq** — distributed background workers
- **SQLAlchemy 2.0** — async ORM with Alembic migrations
- **Docker or Kubernetes** for server-side media processing when configured

## Source layout

Feature code lives in `src/streamarr/modules/<domain>/`. The API, worker and
scheduler start in `src/streamarr/runtime/`. Changes to the database schema
belong in `migrations/versions/`. See the [developer guide](../../docs/docs/developer-guide/overview.md#server-modules)
for module boundaries and test locations.

## Architecture

```
API (FastAPI)
  ├── Auth         JWT + OIDC, invite system, user groups
  ├── Media        Unified model for movies, shows, games, music, books
  ├── Libraries    Plugin-based: each type has its own scoring, naming, import logic
  ├── Search       Local catalog, optional Elasticsearch and metadata providers
  ├── Play         On-demand transcoding (HLS), codec negotiation, trickplay sprites
  ├── Stream       HLS segment serving with token auth
  ├── Downloads    Built-in Usenet and Torrent services, routed by link type
  ├── Indexers     Newznab/Torznab with tier-based search (ID → title fallback)
  ├── Lists        User & system lists, trending, favorites, soft-delete
  ├── Watch Party  Synchronized playback via WebSocket
  └── WebSocket    Real-time events, remote control, device tracking

Worker (Taskiq)
  ├── Library scanning    Scheduled reconciliation, safe removals, probe queueing
  ├── Metadata import    TMDB, IGDB, Open Library, MusicBrainz and optional ListenBrainz rankings
  ├── Release search     Sonarr-inspired matching, quality scoring, language filtering
  ├── Download handling  Queue, monitor, import completed downloads
  ├── Trending           Periodic list updates with release availability checks
  └── Transcoding        FFmpeg container lifecycle, trickplay generation
```

## Quick start

See the [development guide](../../docs/docs/developer-guide/overview.md#working-on-a-single-component) for the API, worker and scheduler. From `apps/server` use Python 3.13 and `uv sync --locked --all-groups`. Prepare a dedicated development database, Redis and signing key before starting the API. The [development Compose configuration](../../compose.dev.yaml) provides the supporting services for a full stack.

## Testing

The test suite uses in-memory SQLite and clears the selected Redis database before each test. Set `PYTEST_REDIS_URL` to a **disposable Redis 7 instance**. Push and device tests use Redis Lua scripts.

```bash
: "${PYTEST_REDIS_URL:?Set a disposable test Redis URL}"
uv run --locked pytest tests/acquisition/test_release_parser.py
uv run --locked pytest -k search
uv run --locked pytest --cov=streamarr
```

## Key Design Decisions

- **Unified media model** — movies, shows, episodes, games, albums, songs share one `MediaItem` table with `media_type` enum and parent/child hierarchy
- **Plugin system** — library types (movies, shows, music, games, books) register via plugins that define media types, scoring rules, naming templates, and import logic
- **Release scoring** uses library preferences, languages, quality and matching rules. See [indexers](../../docs/docs/administration/indexers.md) for the search paths by media type.
- **Acquisition** can start on demand, require approval or run through monitoring and automation. Users need the appropriate permissions. See [requests and reports](../../docs/docs/administration/acquisition.md).

## License

[MIT](../../LICENSE).
