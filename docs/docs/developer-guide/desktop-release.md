---
description: Build the Linux and Windows packages, check playback and input, and verify how Streamarr signs installers for a tagged release.
---

# Desktop releases

Follow [versioning and releases](releases.md) to set the product version. The Quasar package, Tauri shell and installer share a version. The Rust player library is versioned independently.

## Build and verify

Use the dependency lists for your platform in the [desktop workflow](https://github.com/luebke-dev/streamarr/blob/main/.github/workflows/desktop.yml). The desktop shell needs Rust 1.90 or later. Linux needs WebKitGTK, Wayland, libmpv, SDL and GStreamer with WebRTC support. Windows builds need the toolchain and native libraries prepared by `apps/client/src-tauri/scripts/windows-sdk.ps1`.

Run the shared checks at the repository root with dependencies installed.

```bash
./apps/client/src-tauri/scripts/check_versions.sh
(cd apps/client/src-tauri/player && cargo test --locked)
(cd apps/client/src-tauri && cargo test --locked)
(cd apps/client && yarn test:unit && yarn build)
```

| Target | Packaging and checks |
| --- | --- |
| Linux | Run `(cd apps/client && npx tauri build --no-bundle)` and `NO_STRIP=1 python3 -m tools.release.linux` from the repository root with the workflow dependencies. Tauri builds DEB, RPM and AppImage packages with `gamestream` and `libmpv`. CI checks the DEB and starts both the installed DEB and the extracted AppImage with fresh profiles. |
| Flatpak | Put the tested portable Linux executable under `builds/streamarr-linux/` with its release filename. Install Flatpak 1.16 or later, flatpak-builder, elfutils, `org.gnome.Platform//50` and `org.gnome.Sdk//50`. Run `python3 -m tools.release.flatpak` from the repository root. CI installs the resulting bundle in an isolated user directory and checks startup. |
| Windows | The Windows job prepares SDL2 and GStreamer, builds an NSIS installer with `gamestream` and the SDL2 DLL, then tests the installed window. |
| macOS | The [SwiftUI target](https://github.com/luebke-dev/streamarr/tree/main/apps/client/native/apple) is in development. It has a separate build process. |

Test the candidate on a clean profile and as an upgrade. Check sign-in, [video playback](desktop-playback.md), game streaming, input capture and release, and restoration of the previous profile. Verify tray behavior on a desktop with a tray host.

## Publish and recover

Pushing a version tag triggers the [image workflow](https://github.com/luebke-dev/streamarr/blob/main/.github/workflows/images.yml). It signs each installer with Cosign and verifies the workflow identity. Check the [detached Sigstore bundle](../user-guide/desktop.md#installation) for the exact tag and package before distributing it. The separate desktop preview workflow prepares an unsigned draft.

## Automatic updates

The protected `desktop-release` GitHub environment accepts release tags matching `v20*` and requires a maintainer review. Keep `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` in that environment. Keep the public key in `apps/client/src-tauri/tauri.conf.json`. A replacement public key needs a transition build signed with the current key. Keep a secure backup of both credentials.

1. Check the tagged source and installer builds before approving signing. The desktop job collects the x86-64 DEB, RPM, AppImage, Linux standalone binary and Windows NSIS installer listed in `apps/client/src-tauri/update-targets.json`, plus the standalone Flatpak.
2. The job signs each package with the [Tauri updater](https://v2.tauri.app/plugin/updater/) key and the release version. It verifies the signature, version and filename with Minisign before writing `latest.json`. The workflow publishes the manifest and detached signatures alongside the packages and Sigstore bundles.
3. Test an upgrade from the previous updater-enabled build. Confirm that the prompt waits for idle playback, **Later** keeps the app running, and accepting restarts into the new version with the existing profile. Check each supported package format on its target platform.

AppImage has a dedicated updater target. Flatpak gets both detached signatures and stays out of `latest.json`. In its sandbox Streamarr only reports the server's version policy. Test [installing a newer bundle](../user-guide/desktop.md#updates) and check that the Flatpak profile survives. The Flatpak manifest pins the sources for libmpv and its extra dependencies under `apps/client/src-tauri/flatpak/`.

The Linux packaging step uses epoch 1 to migrate existing installs. Debian represents prereleases with `~beta.N` and `~rc.N`. RPM uses release `0.beta.N` for betas, `0.rc.N` for candidates and `1` for the final build. Both package managers sort candidates after betas and before the final version. Download filenames, the executable and the signed manifest keep the public CalVer.

After sign-in, `GET /api/settings/system` supplies `desktop_update.minimum` and `desktop_update.recommended`. The recommendation follows the server's installed CalVer. Update the minimum in `DesktopUpdatePolicy` when an API change requires a newer client. A release must fall in that inclusive range, be newer than the running app and match its channel. The native client selects published Streamarr releases on GitHub and verifies the signed version and package name. Server settings cannot point it at another source or change the verification key.

On Linux, use the desktop build dependencies, the locked client dependencies, OpenSSL and Minisign to exercise the update flow from the repository root.

```bash
STREAMARR_TEST_DESKTOP_UPGRADE=1 python3 -m unittest -v tools.release.test_desktop
```

The fixture creates a temporary signing key, serves disposable packages on loopback over HTTPS and replaces a dummy executable in a temporary directory. If a published installer fails verification, stop distribution, investigate and publish a corrected release with a higher version.
