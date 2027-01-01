---
description: Explore the Streamarr codebase and set up a development environment for the backend and client applications.
---

# Development setup { #set-up-a-streamarr-development-environment }

Choose a component below or run the development stack on a dedicated Linux machine. If you want to run a media server, start with the [installation guide](../getting-started/installation.md).

## Monorepo layout

| Path | Contents |
|------|----------|
| `apps/server/` | FastAPI REST API + TaskIQ workers (Python 3.13, SQLModel/SQLAlchemy async, Alembic) |
| `apps/client/` | Quasar 2 and Vue 3 for web, Tauri 2 desktop and Capacitor 7 mobile clients |
| `services/coordinator/` | WebRTC game-streaming server (Rust, GStreamer) |
| `services/downloaders/` | Rust services in `torrent/`, `usenet/` and `ytdlp/`, with shared code in `common/` |
| `deployment/` | Docker Compose, Helm chart, installer, backup tooling |
| `images/` | FFmpeg, proxy configuration, Wine and RetroArch |
| `tests/` | Browser and deployment tests across applications |
| `tools/` | Release versioning and repository quality checks |
| `deployment/monitoring/` | Example configuration for external monitoring |
| `docs/` | This MkDocs Material site |

The API serves HTTP under `/api` and WebSockets under `/api/ws` and feature-specific routes. The development stack uses PostgreSQL for application data, Redis for tasks, caching and messaging, and Elasticsearch for search.

Connect the event socket at `/api/ws` over TLS. Offer `streamarr.v1` and `auth.<access token>` in `Sec-WebSocket-Protocol`. The server selects `streamarr.v1` only. The optional `device_id` query parameter must match the signed device. Upgrade the server and clients together when moving from URL authentication.

Keep query strings, request headers and referrers out of proxy logs. Some native players need scoped playback tickets in media URLs. The built-in proxy records the HTTP method, status and elapsed time.

Remote controls use the receiving account and device ID together. Each API worker subscribes to the command channels for its connected devices. Keep all API workers on the same release and Redis instance. With a custom Redis ACL, allow `PUBSUB CHANNELS` and `PUBSUB NUMSUB` for device discovery alongside publishing and subscribing. Workers refresh the list every 30 seconds to recover from missed events or a worker exit.

The [Apple targets](https://github.com/luebke-dev/streamarr/tree/main/apps/client/native/apple) are in development. iOS reuses the Quasar UI through Capacitor. macOS and tvOS share a SwiftUI application. For supported packages, see [versioning and releases](releases.md).

## Server modules

Start in `apps/server/src/streamarr/modules/` for a feature. For example, playback
owns its HTTP routes, services, schemas and background tasks. Keep persistence
models next to their feature. Only create a subdirectory when the feature needs it.

- `api/router.py` combines the feature routers. Dependencies used by multiple routes live in `api/`.
- `runtime/` starts the API, worker and scheduler and registers the models. Import individual models from their owning modules.
- `core/` contains configuration and the database session lifecycle. `infrastructure/` holds shared adapters for storage, messaging, caching and observability.
- `integrations/` contains external providers. Use `shared/` for small helpers that have no feature owner.
- Give each Taskiq job a stable explicit name and register its module in `runtime/tasks.py`. Queued jobs survive Python package moves this way.

Place backend tests in `apps/server/tests/<domain>/`, HTTP tests in `apps/server/tests/api/`
and import checks in `apps/server/tests/architecture/`. Run Alembic from
`apps/server/`. Its revision history is in `migrations/versions/`.

### Add a music release source

The metadata registry under `modules/metadata/services/metadata.py` opens enabled providers with the `new_recordings` capability. Implement `RecordingProvider` from `modules/metadata/providers/recordings.py` to add another source. Resolve a public artist ID, return dated `NewRecording` entries for the requested interval and map each selected recording to a catalog song. Keep provider-specific edition checks in that adapter. A failed request must raise an error so a temporary outage cannot clear a playlist.

The worker handles favorites, play counts, visibility, duplicate songs and the weekly schedule. Run `tests/api/test_release_radar.py` and `tests/music/test_musicbrainz_catalog.py` to check the contract.

## Client modules

Start in [apps/client/src/features](https://github.com/luebke-dev/streamarr/tree/main/apps/client/src/features). Keep a feature's pages, components, Pinia stores, API calls and tests together. For example, `gaming/couch-play` owns player seats, while `gaming/controllers` handles input across game modes.

- Put reusable controls, HTTP transport, session state and device queries in `src/shared/`. Common modules must stay independent of features and page routing.
- Keep Tauri and Capacitor calls in `src/platform/`. Browser, Android and desktop players report the same decoder fields through `src/platform/capabilities.js`. A native probe failure leaves support unknown so the next call can retry.
- Connect the modules in `src/boot/`, `src/router/` and `src/layouts/`. Keep feature code independent of these entry points.
- Add matching English and German keys to the feature's files in `src/i18n/`. Keep interpolation parameters identical.
- Place feature tests in a nearby `tests/` directory. Use `test/vitest/` for shared setup and cross-feature checks.

Run `yarn check:architecture` in `apps/client` to check imports, static cycles, unreachable modules, duplicate functions and unused exports. The check follows lazy route imports and workers when determining which modules the app uses.

## Running the full stack

`compose.yaml` starts the production stack with published images. For local builds, use `compose.dev.yaml` in a clean, separate checkout. Only the networkless `coordinator-runtime` service has Docker socket access. The Python API and worker send media tasks to Coordinator over the internal network. Several ports listen on all interfaces. Use an isolated development machine with Docker Compose and `/dev/dri`.

Run the following once at the repository root in a fresh shell. It creates private development credentials and paths in a new `.env`. It stops if the file already exists. Environment variables exported in your shell take precedence over this file, so keep deployment credentials out of the shell.

```bash
python3 - <<'PY'
from pathlib import Path
from secrets import token_hex

data = Path.cwd() / "data" / "development"
with Path(".env").open("x") as env:
    Path(".env").chmod(0o600)
    print("COMPOSE_PROJECT_NAME=streamarr-dev", file=env)
    for name in ("POSTGRES_PASSWORD", "SECRET_KEY",
                 "COORDINATOR_JWT_SECRET", "DOWNLOADER_WEBHOOK_SECRET"):
        print(f"{name}={token_hex(32)}", file=env)
    for name, folder in (("DATA_DIR", data),
                         ("COORDINATOR_HOST_STATE_DIR", data / "state"),
                         ("COORDINATOR_HOST_XDG_RUNTIME_DIR", data / "runtime")):
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        print(f"{name}={folder}", file=env)
PY
docker compose -f compose.dev.yaml config -q
```

Compose generates the container database and Redis URLs. To build and start the services, run the following from the same directory.

```bash
docker compose -f compose.dev.yaml up -d --build
docker compose -f compose.dev.yaml ps -a
docker compose -f compose.dev.yaml logs --tail=80 migrate backend-python
```

The `migrate` service runs `alembic upgrade head` before the API, worker and scheduler start. An exit code of zero is expected. Open `http://localhost:3001` and follow the [first-run guide](../getting-started/quick-start.md). Use `docker compose -f compose.dev.yaml down` to stop the stack. The bind-mounted data and named volumes remain.

## Working on a single component

Run each example from the repository root.

=== "Backend"

    Install Python 3.13 and [uv](https://docs.astral.sh/uv/). For a host process, configure a development `DATABASE_URL`, `REDIS_URL` and `SECRET_KEY` in your environment. Use the same values for all three processes. The Compose Redis service is internal. Keep your test Redis separate.

    ```bash
    cd apps/server
    uv sync --locked --all-groups
    uv run --locked alembic upgrade head
    uv run --locked python -m streamarr.runtime.server --reload
    ```

    In two more terminals inside `apps/server`, start the worker and scheduler.

    ```bash
    uv run --locked python -m streamarr.runtime.worker
    ```

    ```bash
    uv run --locked taskiq scheduler streamarr.runtime.tasks:scheduler
    ```

=== "Web and desktop"

    Use Node 22 and Yarn Classic. Quasar listens on port 9000. It forwards HTTP and WebSocket requests under `/api` to the development proxy on port 8000. The proxy uses the session ticket to reach the correct Coordinator host.

    ```bash
    cd apps/client
    yarn install --frozen-lockfile
    yarn dev
    ```

    For the desktop shell, run `yarn dev:tauri` in place of `yarn dev`. See [desktop builds](desktop-release.md) and [Android builds](android-push.md) for native packaging.

=== "Rust services"

    Check the shared downloader code and all three services with Cargo. For Coordinator, the Compose build supplies GStreamer and its development libraries. Rebuild the image when changing Rust code.

    ```bash
    cargo check --locked --manifest-path services/downloaders/common/Cargo.toml
    cargo check --locked --manifest-path services/downloaders/torrent/Cargo.toml
    cargo check --locked --manifest-path services/downloaders/usenet/Cargo.toml
    cargo check --locked --manifest-path services/downloaders/ytdlp/Cargo.toml
    docker compose -f compose.dev.yaml up -d --build coordinator
    ```

    The [admin queue](../administration/downloaders.md#administrator-api) reads one live snapshot per downloader. For jobs missing from that snapshot, the server signs a `GET /api/status/jobs?ids=…` request with up to 128 comma-separated UUIDs. The response maps known terminal jobs to `completed`, `failed`, `missing_segments` or `cancelled`. An absent key leaves the saved status unchanged. A completed transfer still needs a successful import.

=== "Docs"

    The docs use MkDocs Material. Open [the local documentation](http://127.0.0.1:8000/docs/) after starting the development server. The separate product website supplies `/`, `/apps/` and `/link/` in the public build.

    ```bash
    cd docs
    uv run --locked mkdocs build --strict
    uv run --locked mkdocs serve
    ```

## Testing and linting

!!! warning "Use disposable Redis data"
    Backend tests use in-memory SQLite. The test fixture clears the selected Redis database before each test. Set `PYTEST_REDIS_URL` to an isolated Redis 7 test instance. Some tests use Redis Lua scripts. Otherwise the fixture falls back to `REDIS_URL` or the local test database.

After installing dependencies, run the required checks from the repository root.

```bash
(cd apps/server && uv run --locked ruff check src)
(cd apps/server && uv run --locked mypy @mypy-core.txt)
(cd apps/server && uv run --locked python ../../tools/quality/check_backend.py "$(git merge-base HEAD origin/main)")
(cd apps/server && : "${PYTEST_REDIS_URL:?Set a disposable test Redis URL}" && uv run --locked pytest -q --cov=streamarr --cov-precision=2 --cov-report=xml --cov-fail-under=80)
yarn --cwd apps/client test:unit
yarn --cwd apps/client lint
yarn --cwd apps/client check:architecture
bash tests/installation/test-installer.sh
```

Backend CI requires at least 80% line coverage. After the tests pass, GitHub Actions uploads `apps/server/coverage.xml` to [Codecov](https://app.codecov.io/gh/luebke-dev/streamarr). The report covers the Python backend and highlights changed lines in pull requests. Codecov checks are advisory. Local test runs keep the report on your machine.

Production lint and the core type check must pass, including payments, downloads, personal integrations and MCP. For the rest of the backend, CI compares mypy diagnostics and Ruff findings in tests and migrations with the base commit. Moving a line keeps an existing finding, while adding a duplicate or replacing it with a different error fails the check. Fetch `origin/main` before running the comparison locally.

For faster feedback, use `uv run --locked pytest -k search` in `apps/server` or `yarn test:unit:watch` in `apps/client`. The frontend `format` command rewrites files.

## Git hooks

Run these commands at the repository root with Python 3.13, uv, Node, Yarn Classic, Go, rustfmt and Docker Compose v2 or newer. Ensure the Go bin directory is on your PATH. Skip the Gitleaks installation if it is already available.

```bash
uv sync --directory apps/server --locked --all-groups
yarn --cwd apps/client install --frozen-lockfile
go install github.com/zricethezav/gitleaks/v8@v8.24.3
export PATH="$(go env GOPATH)/bin:$PATH"
apps/server/.venv/bin/prek install
```

Run the installed `prek` binary from `apps/server/.venv/bin/`. Repeat `prek install` after changing the installed stages. The hooks read files without rewriting them.

- **Pre-commit** checks staged content for conflicts, private keys, secrets and new files over 5 MiB. It validates TOML, YAML (excluding Helm templates), release versions and applicable Ruff and ESLint rules. Ruff format, Prettier and rustfmt require new and previously formatted files to stay formatted. Files already failing formatting at HEAD can be cleaned up separately.
- **Pre-push** runs the repository unit tests. Changes to the backend trigger the same mypy scope used by CI. Frontend changes trigger focused Vitest tests. Deployment changes trigger Compose validation without starting containers.
- Run `prek run --all-files` and `prek run --stage pre-push --all-files` to exercise both stages. Gitleaks checks the staged diff locally and the incoming commit range in CI.

The commit-msg hook expects `type(scope): description`. Scope is optional. Choose `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style`, or `test`. Add `!` before the colon for a breaking change and leave a blank line before a body or footer.

```text
feat(downloaders): detect internal services
fix(setup): keep library edits in the wizard
refactor(api)!: remove the legacy endpoint
```

The Commit checks workflow validates new non-merge commits on pull requests and pushes to main. It uses the same Python checker as the local hook.

## Key ports

| Service | Port (`compose.dev.yaml`) | Notes |
|---------|--------------------|-------|
| Backend (nginx proxy) | 8000 | Proxies to the FastAPI container |
| Frontend | 3001 | `yarn dev` uses **9000** instead |
| Coordinator | 8009 (API), 8099 (stream WS) | |
| Torrent / usenet downloader | 3002 / 3003 | Each listens on 3000 internally |
| PostgreSQL / Elasticsearch | 5432 / 9200 | Bound to localhost only |

See [administration](../administration/overview.md) for manual tasks and [maintenance and backups](../administration/maintenance.md) for recovery.
