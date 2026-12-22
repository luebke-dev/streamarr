# Streamarr on Apple platforms

These are development targets. No signed application or TestFlight build is included.

| Device | Interface | Playback |
| --- | --- | --- |
| iPhone and iPad (iOS 16+) | Same Quasar application as Android, packaged with Capacitor | The web player uses WebKit. The native bridge provides Keychain storage and an audio session. |
| Mac (macOS 13+) and Apple TV (tvOS 16+) | One SwiftUI application with platform-specific navigation and focus | AVPlayer for local songs, film and episode playback. Direct files and HLS share the server's timeline. |

Use an HTTPS Streamarr address with a trusted certificate. Tokens stay in the device's Keychain. No Apple account is needed to run the Swift package tests.

## iPhone and iPad

On a Mac with a compatible Xcode, use Python 3.9+, ImageMagick 7, the repository's Node version and Yarn Classic. Run from `apps/client`.

```sh
yarn install --frozen-lockfile
(cd src-capacitor && yarn install --frozen-lockfile)
yarn build:ios
open src-capacitor/ios/App/App.xcodeproj
```

Choose the App scheme and a simulator. For hardware, select a signing team and a bundle identifier that belongs to it. The script uses the pinned Capacitor Swift Package Manager template and copies the shared interface. Edit the sources under `native/apple` and `src` and rebuild. The generated project is ignored by Git. Set `APPLE_BUILD_NUMBER` to an increasing integer when packaging.

## Mac and Apple TV

Install XcodeGen, ImageMagick 7 and Python 3.9+. Run from `apps/client`.

```sh
yarn prepare:apple
open native/apple/Streamarr.xcodeproj
```

Select `StreamarrMac` or `StreamarrTV`. To compile without distribution signing on a Mac with the matching SDKs installed, run from `native/apple`.

```sh
xcodebuild -project Streamarr.xcodeproj -scheme StreamarrMac -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build
xcodebuild -project Streamarr.xcodeproj -scheme StreamarrTV -destination 'generic/platform=tvOS Simulator' CODE_SIGNING_ALLOWED=NO build
```

Use a local password. If your server is registered with Streamarr Link, you can also enter its address and scan the two-minute sign-in code from a signed-in Streamarr phone. Confirm the number on both devices. An account signed in through OIDC can approve the code, too. The TV and Mac poll the selected server directly.

The native client currently browses local movies, shows, albums, artists and songs. Try searching, opening a season or album, playing an artist and resuming a track on another client. The server returns the available songs in disc order. Resuming a song also restores its album queue when the parent album is available.

The SwiftUI client is still missing the full Quasar interface, game streaming, offline downloads, remote control and push integration. TV distribution also needs branded store assets. No Android-specific playback, input or notification plugin runs on iOS.

## Checks

`swift test` from this directory exercises the shared Swift package, including account isolation, token refresh, QR exchange and playback offsets. Run it on Linux or macOS with Swift 5.9+. Run the Quasar tests from `apps/client` with `yarn test:unit`.

Before distribution, run the signed apps on devices. Check local and QR sign-in, a relaunch, a server change and logout. Verify audio under screen lock, background playback, direct video and transcoded HLS, the Apple TV remote, interruption recovery and VoiceOver.
