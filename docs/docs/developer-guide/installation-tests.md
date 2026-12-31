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
| Private data | Each Linux seat can edit a nested preferences folder and a selected data file. Edits survive restarting that profile. A new guest receives the original settings. |
| Update and rollback | Each version uses its own working directory. Resetting one player's mods preserves saves and the shared build. |
| Offline Windows installer | The prerequisite runs in the setup prefix. Setup finds the selected language and required volumes, writes to `S:\` and verifies the result. Unselected extras stay out. |
| Corrupt last volume | Setup creates a runnable file before failing its last check. The manager refuses to proceed. The original package remains intact. |
| Visual assistance | A local test double locates the control in the actual dialog pixels. The server requires approval, checks the screen again and sends one click. Replaying the approval fails. |
| Clean starts | Two fresh Wine profiles must launch without installer files or setup-only registry state. Each profile initializes separately and edits its own copy of the language file. The shared file digests stay unchanged. |

The Wine test uses a headless compositor inside the container. During
the unpacking phase the image can remain static while output grows.
The adapter supplies the test window and forwards the reviewed click
through a fixture-only channel. The model endpoint and Coordinator HTTP
transport are local doubles. The separate Rust tests cover authenticated
frame access, input release and revocation without a connected player.

### Check a GE-Proton installer

Use a Docker host with the standard Streamarr sandbox for GE-Proton,
the matching Linux runner, and the verified release and Steam runtime
already in its cache. Use disposable profiles and the same source fixture
as the Wine test. Build the fixture with `INSTALL_DRIVE` set to `"I:"`.
Select the corresponding version in the installation plan and check
the two pinned package digests. Leave the installer offline and the
package mounts read-only.

In a GE-Proton 10-28 run, the clean fixture produced three verified
files. Two new profiles started from those files and left all three
digests unchanged. With a corrupt last volume the installer had already
written its executable before returning code 20. The managed runner
reported failure and blocked verification. Repeat both cases when
updating Proton. A successful wrapper launch alone can hide a Windows
exit code. During the clean launch check, verify that the reviewed game
executable stays mapped in a child process for five seconds.

## Check the server and client

Use a **disposable test Redis** for pytest. The server fixtures clear
the selected test database. Run these commands in `apps/server` with
`PYTEST_REDIS_URL` set to that isolated instance.

```bash
python -m pytest tests/api/test_game_installations.py tests/api/test_automatic_installation.py \
  tests/api/test_managed_launch.py tests/api/test_game_archives.py \
  tests/api/test_installation_proton.py \
  tests/api/test_game_acquisition_api.py \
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

The download test holds one import open after its file registration commits.
Thirty more deliveries of the same job must return without copying it again.
Recovery retries a separate interrupted job and leaves the running import's
last attempt intact. For a shared video without a release ID, 24 concurrent
registrations must yield one file entry for each of the two episodes.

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

## Archive checks

Install libarchive and libseccomp on Linux. The service image includes
both. Install 7-Zip and xorriso in the test environment to generate
split 7z and ISO 9660 fixtures. Python generates the ZIP and single-volume
RAR 4 and 5 fixtures, including a changed payload with its original checksum.
Use `tests/api/test_game_archives.py` to exercise the download receipt and
confirm that a failed check leaves the source in place and never opens an
installer session. The tests use synthetic files and never mount disc images.
Check rejection
of incomplete volumes, changed contents, unsafe paths, links, cancellation
and insufficient space. Test the actual service image as an unprivileged
user with a read-only root and no network. The reader needs only the input
descriptors and a pipe. The parent validates every name and writes files
in a new private directory.

The checks above exercise isolated Linux, Wine and GE-Proton programs. Separate tests
are needed for real store entitlements, hardware video encoding, physical
controllers and a specific game's compatibility. Decline untrusted
installers or use a dedicated disposable virtual machine outside Streamarr.
