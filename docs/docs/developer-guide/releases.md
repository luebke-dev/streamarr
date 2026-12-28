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
- A full version selects one release. `sha-<commit>` selects the verified build from the main branch. A release of the same source has a separate tag and signing identity. Use a digest to pin exact image content.

### Image signatures

The trusted publish job checks each candidate against the digest emitted by the build. After installation and upgrade tests pass, it signs every manifest listed in `tools/release/images.py` with Cosign. This includes the shared runner base, the individual runners and all three downloaders. It verifies the GitHub Actions identity, issuer and source commit before updating any channel. The production Compose and runner assets refer to these manifests by digest. A local Docker Compose pull enforces the digest. Checking the signing identity separately requires Cosign.

For a new preview snapshot, start from a clean checkout, use the full commit ID of a successful `main` image build and run the following from the repository root with Docker Buildx and Cosign installed.

```bash
python3 tools/release/images.py --preview "$revision"
git diff -- deployment/docker/docker-compose.yml deployment/docker/runner.yaml deployment/helm/streamarr/values.yaml
bash tests/installation/test-installer.sh
bash tests/installation/test-helm.sh
```

The helper checks every signature against the image workflow on `refs/heads/main` before writing any file. Review and commit the updated pins together. Changing the installer defaults does not create a release or move the beta channel.

Run `python3 tools/release/version.py notes` to preview the changelog section for the current version. The tag workflow requires exactly one matching entry with an **Upgrade notes** section. GitHub appends the pull request summary.

The workflow publishes the Compose and runner files, gaming overrides, environment example, bundled management script, signed apps and desktop update manifest. It signs the combined `SHA256SUMS` with the same workflow identity as the desktop installers. See [Verify a release](../getting-started/installation.md#verify-a-release). GitHub marks betas as prereleases. Older maintenance lines keep their own month tags without moving the default channel backwards.

## Upgrade notes and migrations

Treat schema changes as forward migrations. Run `alembic upgrade head` before starting the new application processes. Compose runs its `migrate` service once. Helm uses a [migration hook](../administration/advanced/helm.md#database-migrations).

Record each migration and any operator actions under **Upgrade notes** in `CHANGELOG.md`. Include the data changes in the migration. When extending the media type enum, run `apps/server/tests/migrations/test_mediatype_enum_migrations.py` and verify the upgrade on PostgreSQL.

## Native apps and rollback

The image workflow calls the existing Android and desktop builds on version tags. It collects two unsigned APKs, a DEB, an RPM, a Linux standalone binary and a Windows installer. Configure the repository secret `ANDROID_GOOGLE_SERVICES_JSON` for the Firebase build. Limit the `android-release` environment to version tags and require a maintainer review. Store a base64-encoded single-key keystore in `ANDROID_KEYSTORE_BASE64` and its password in `ANDROID_KEYSTORE_PASSWORD`. The signing job expects one password for both the store and the key.

Review the tagged workflow and candidate before approving the separate `android-release` and `desktop-release` environments. The signing jobs run after installation tests and client builds. Android verifies the APK package and version, signs with apksigner and checks the signatures. The [desktop job](desktop-release.md#automatic-updates) verifies versioned package signatures and prepares the updater manifest. Release assets include detached [Sigstore bundles](../user-guide/desktop.md#installation) for the desktop packages and manifest, plus SHA-256 checksums. Both jobs must pass before a version tag is published.

Before rolling back, check migrations and restore the matching database and keys if necessary. See [Compose recovery](../administration/updates.md).
