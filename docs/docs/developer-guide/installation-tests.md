---
description: Verify PC package handling, isolated runner starts, shared builds and concurrent jobs with disposable test data.
---

# Shared installation tests

Use these checks for changes to [shared games](../administration/shared-games.md),
the Coordinator broker or the [assistant](../administration/assistant.md).
Start in a clean development checkout with the server test dependencies.
The fixtures use small programs built from source in
`apps/server/tests/gaming/fixtures/`. No store login or commercial game is
needed.

## Check the runner contract

Use an x86-64 Linux machine with rootless Podman and resource limits.
Prepare local copies of the Streamarr runner base and Wine images.
The test containers use local images only. Pass `--image` to select an
alternate local tag for the respective runner. Each run packages the
current Python agent from the checkout into its own temporary directory.

Use a native C compiler for Linux. For Windows use
`x86_64-w64-mingw32-gcc` or pass `--compiler /path/to/zig` with its
Windows toolchain available. Allow at least 4 GiB of free space beyond
the expected working set. Run from `apps/server` with the development
environment active.

```bash
export PYTHONPATH="$PWD/src:$PWD"
export SECRET_KEY="$(openssl rand -hex 32)"
python tests/gaming/fixtures/portable_linux.py
python tests/gaming/fixtures/offline_setup.py --negative --assistant
```

| Check | Expected observation |
| --- | --- |
| Portable native program | Four simultaneous seats see the same asset inode. Restarting a player restores private state. A new guest starts empty. |
| Update and rollback | Each version uses its own working directory. Resetting one player's mods preserves saves and the shared build. |
| Offline Windows installer | The prerequisite runs in the setup prefix. Setup finds the selected language and required volumes, writes to `S:\` and verifies the result. Unselected extras stay out. |
| Corrupt last volume | Setup creates a runnable file before failing its last check. The manager refuses to proceed. The original package remains intact. |
| Visual assistance | A local test double locates the control in the actual dialog pixels. The server requires approval, checks the screen again and sends one click. Replaying the approval fails. |
| Clean starts | Two fresh Wine profiles must launch without installer files or setup-only registry state. Private initialization runs separately. The shared file digests stay unchanged. |

The Wine test uses a headless compositor inside the container. During
the unpacking phase the image can remain static while output grows.
The adapter supplies the test window and forwards the reviewed click
through a fixture-only channel. The model endpoint and Coordinator HTTP
transport are local doubles. The separate Rust tests cover authenticated
frame access, input release and revocation without a connected player.

## Check the server and client

Use a **disposable test Redis** for pytest. The server fixtures clear
the selected test database. Run these commands in `apps/server` with
`PYTEST_REDIS_URL` set to that isolated instance.

```bash
python -m pytest tests/api/test_game_installations.py tests/api/test_automatic_installation.py \
  tests/api/test_managed_launch.py tests/api/test_game_acquisition_api.py \
  tests/api/test_game_launchers.py tests/api/test_assistant.py tests/gaming
```

The Python and Rust checks share a launch request in
`services/coordinator/src/runtime/control/fixtures/setup.json`.
Changes to the launch contract must pass both sides. Run
`cargo test --locked` in `services/coordinator` with the development
GStreamer dependencies. Run `yarn vitest run features/admin/installations
features/gaming/launchers features/gaming/streaming` in `apps/client`.

## Check PostgreSQL concurrency

Create a fresh, **disposable** PostgreSQL database and user, both named
`issue_migration`, on a loopback-only test server. Use a new random
password. Set `PYTEST_INSTALLATION_DATABASE_URL` to its
`postgresql+asyncpg` URL with host `127.0.0.1` and no query string. The
test requires empty media and user tables. Run from `apps/server`.

```bash
: "${PYTEST_INSTALLATION_DATABASE_URL:?Set the disposable database URL}"
DATABASE_URL="$PYTEST_INSTALLATION_DATABASE_URL" python -m alembic upgrade head
python -m tests.integration.postgres_queues
```

Expect one installation for 24 download receipts plus eight duplicate
events. With two seats, 24 concurrent starts admit two players. After one
exit, only one of 12 further starts can use the seat. A running container
observed before the API records its ID must consume only one seat.

The translation test submits the same four titles in opposite orders
from 16 callers. Two target languages yield eight jobs. While responses
are pending it cancels one request, edits a description, locks another
and inserts a provider translation. Only valid results may become visible.
Dispose of the isolated database after the run.

## Compatibility boundaries

Start with portable games and self-contained offline installers that can
write to an explicit destination. Move a game that needs an online licence
check, a live store client or a mutable install into a personal profile.
For each new store adapter, verify the product ID, edition, components and
allowed copies for each account before sharing. A successful inventory
sync is an observation of that store's catalog.

Keep opaque archives and disc images out of the launch path. An extraction
adapter would need to confine every output path, reject unsafe links,
bound file counts and expanded size, verify the complete set of parts
and preserve seeding files. GE-Proton needs a verified disposable runtime
before it can participate in this workflow.

The checks above exercise isolated Linux and Wine programs. Separate tests
are needed for real store entitlements, hardware video encoding, physical
controllers and a specific game's compatibility. Decline untrusted
installers or use a dedicated disposable virtual machine outside Streamarr.
