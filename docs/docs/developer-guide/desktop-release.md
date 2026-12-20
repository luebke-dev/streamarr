---
description: Build Linux and Windows packages and verify native playback before publishing Streamarr Desktop.
---

# Desktop releases

Follow [Versioning and releases](releases.md) to set the product version. The web UI, the Tauri shell and the bundle must agree. The player library has its own version.

## Build and verify

Run these checks at the repository root with the desktop dependencies installed.

```bash
./apps/client/src-tauri/scripts/check_versions.sh
(cd apps/client/src-tauri/player && cargo test --locked)
(cd apps/client/src-tauri && cargo test --locked)
(cd apps/client && yarn test:unit && yarn build)
```

Check the desktop CI jobs for each supported target. Install the candidate on a clean profile and upgrade an existing installation. Verify login, [embedded playback](desktop-playback.md), game streaming, input capture and restoration of the previous profile.

## Publish and recover

The desktop updater reads the project release feed independently of the selected media server. Check that the signed artifacts match the configured public key and that each feed URL serves the correct platform package. Keep signing keys in the release environment.

If an artifact fails verification, withdraw that platform from the feed. Keep previously published packages immutable. Clients already running the faulty version need a corrected release with a higher version number. Removing a feed entry only prevents additional updates.
