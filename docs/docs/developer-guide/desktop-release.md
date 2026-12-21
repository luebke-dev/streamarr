---
description: Build the Linux and Windows packages, check playback and input, and verify how Streamarr signs installers for a tagged release.
---

# Desktop releases

Follow [versioning and releases](releases.md) to set the product version. The Quasar package, Tauri shell and installer share a version. The Rust player library is versioned independently.

## Build and verify

Use the dependency lists for your platform in the [desktop workflow](https://github.com/luebke-dev/streamarr/blob/main/.github/workflows/desktop.yml). Linux needs WebKitGTK, Wayland, libmpv, SDL and GStreamer with WebRTC support. Windows builds need the toolchain and native libraries prepared by `apps/client/src-tauri/scripts/windows-sdk.ps1`.

Run the shared checks at the repository root with dependencies installed.

```bash
./apps/client/src-tauri/scripts/check_versions.sh
(cd apps/client/src-tauri/player && cargo test --locked)
(cd apps/client/src-tauri && cargo test --locked)
(cd apps/client && yarn test:unit && yarn build)
```

| Target | Packaging and checks |
| --- | --- |
| Linux | From `apps/client` run `npx tauri build --bundles deb,rpm`. The Linux configuration enables `gamestream` and `libmpv`. CI inspects the package contents and dependencies, installs the DEB and tests startup. |
| Windows | The Windows job prepares SDL2 and GStreamer, builds an NSIS installer with `gamestream` and the SDL2 DLL, then tests the installed window. |
| macOS | The [SwiftUI target](https://github.com/luebke-dev/streamarr/tree/main/apps/client/native/apple) is in development. It has a separate build process. |

Test the candidate on a clean profile and as an upgrade. Check sign-in, [video playback](desktop-playback.md), game streaming, input capture and release, and restoration of the previous profile. Verify tray behavior on a desktop with a tray host.

## Publish and recover

Pushing a version tag triggers the [image workflow](https://github.com/luebke-dev/streamarr/blob/main/.github/workflows/images.yml). It signs each installer with Cosign and verifies the workflow identity. Check the [detached Sigstore bundle](../user-guide/desktop.md#installation) for the exact tag and package before distributing it. The separate desktop preview workflow prepares an unsigned draft.

The current release workflow publishes installers for manual upgrades. Tauri's update plugin requires a separate feed and signing key. A Sigstore bundle cannot serve as that feed. If an installer fails verification, stop distribution and publish a corrected release with a higher version after checking the cause.
