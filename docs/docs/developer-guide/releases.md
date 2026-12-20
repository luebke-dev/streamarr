---
description: Understand Streamarr’s calendar versioning, release process and container image tags.
---

# Versioning and releases

Streamarr uses **CalVer**. The first release of a month is `YYYY.M.0`, followed by fixes such as `2026.12.1`. A preview looks like `2026.12.0-beta.1`. Months use 1–12, patches 0–99 and betas 1–99, all without leading zeros.

## Prepare a release

Use the existing version script from the repository root. Choose one command for the next build.

| Command | Result |
| --- | --- |
| `python3 tools/release/version.py next beta` | Start the current calendar month or increment its beta number. |
| `python3 tools/release/version.py next stable` | Finalize the current beta. |
| `python3 tools/release/version.py next patch` | Increment the current stable patch, even after the month changes. |
| `python3 tools/release/version.py set 2027.1.0-beta.1` | Prepare a specific version, for example a preview for next month. |

`VERSION` is the source of truth. The script updates the Python, web, Capacitor and Tauri manifests, the Rust and Python lockfiles and Helm’s `appVersion`. Internal crates and the Helm chart itself have independent versions. Python package metadata normalizes `-beta.1` to `b1`. The system API displays the original form. Android derives a numeric code with space for successive betas before the final release.

1. Record operator actions under **Upgrade notes** in `CHANGELOG.md`. Review the version changes with `python3 tools/release/version.py check`.
2. Commit and review the release changes. For a maintenance fix, start from the previous release of that month.
3. When CI passes, tag the exact commit and push that tag.

```bash
version=$(python3 tools/release/version.py show)
git tag -a "v$version" -m "Streamarr $version"
git push origin "v$version"
```

The tag starts publication. The calendar alone never deploys code. Each new monthly line requires a published beta. Patches require the previous stable patch and can ship at any time.

## Image channels

The image workflow builds a candidate for each component on GHCR. Both installation paths test that build before promotion. The browser test creates the administrator and a library, signs in and requests a scan. The workflow also checks systemd restart and backup recovery.

- **stable** and **latest** always follow the same stable image. A monthly tag such as `2026.12` follows its patches.
- **beta** follows the latest preview and then the final release. A maintenance patch cannot replace a newer preview.
- **dev** follows tested pushes to main. The old `main` alias remains available for existing deployments.
- A full version selects one release. `sha-<commit>` identifies a source revision. Use a digest to pin exact image content.

GitHub creates release notes from changes and attaches the production Compose file, environment example, maintenance script and transcoding override. Betas are marked as prereleases. Older maintenance lines keep their own month tags without moving the default channel backwards.

## Upgrade notes and migrations

- Migrations are forward-only and run as their own step (`alembic upgrade head`,
  the compose `migrate` service, or the chart's pre-upgrade hook) before any app
  process starts.
- Every release that adds a migration says so under **Upgrade notes** in the
  CHANGELOG, because an operator reading a list of fixes will not guess it.
- Enum and column drift between the plugin-generated models and PostgreSQL is
  caught by a test (`apps/server/tests/migrations/test_mediatype_enum_migrations.py`) rather than
  by a 500 on a live instance: a `mediatype` value that no migration adds is the
  exact failure that produced three broken endpoints.
- A release never requires a manual data fix. If a change cannot be expressed as a
  migration, it is not ready to ship.

## Native apps and rollback

The image workflow calls the existing Android and desktop builds on version tags. It collects two unsigned APKs, a DEB, an RPM and a Windows installer. Configure the repository secret `ANDROID_GOOGLE_SERVICES_JSON` for the Firebase build. Limit the `android-release` environment to version tags and require a maintainer review. Store a base64-encoded single-key keystore in `ANDROID_KEYSTORE_BASE64` and its password in `ANDROID_KEYSTORE_PASSWORD`. The signing job expects one password for both the store and the key.

Review the tagged workflow and candidate before approving the environment. The signing job runs after installation tests and client builds. It verifies the APK package and version, signs with apksigner and checks the signatures. Desktop packages use detached Sigstore bundles with GitHub Actions identity. See [desktop verification](../user-guide/desktop.md#installation). Release assets include these files and SHA-256 checksums. Automatic desktop installation requires a separate updater feed and signing key.

Before rolling back, check migrations and restore the matching database and keys if necessary. See [Compose recovery](../getting-started/installation.md#updates-and-recovery).
