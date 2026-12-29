---
description: Configure direct or Firebase notifications for Android playback and game sessions.
---

# Android push notifications

Both builds use the same Android app ID (`dev.luebke.streamarr`). Android automatically registers for media session updates at sign-in and for game session updates when the account has gaming access. Allow notifications in Android to see session cards. The direct build needs no Google configuration. Both builds require a reachable Streamarr API and Android notification permission.

The Streamarr API, Taskiq worker and scheduler must run the same code and use the same Redis and Coordinator configuration. The API queues explicit launches and stops immediately. The scheduler checks changes including device count, inactivity and sessions that ended on the game server once per minute. A missing push connection falls back to the existing session checks.

## Android builds

The Android debug workflow tests and builds the direct APK on pull requests. On `main` it also builds the Firebase APK. Set the GitHub Actions secret `ANDROID_GOOGLE_SERVICES_JSON` to the raw Android client JSON for `dev.luebke.streamarr`. The workflow passes it through a BuildKit secret mount. The resulting app includes the client configuration. Keep the Firebase service account on the bridge host only.

Pull request and branch builds use debug signing. Version tags build two unsigned release APKs and a separate [Play bundle](releases.md#google-play). A signing job signs the APKs with the same release key. Google Play uses a dedicated upload key.

From the repository root, build and extract the direct APK.

```sh
podman build -t streamarr-direct -f apps/client/Containerfile.android apps/client
mkdir -p dist/apks
podman run --rm -v "$PWD/dist/apks:/out:Z" streamarr-direct
```

For the Firebase build, register the Android app ID in Firebase. Download the Android client configuration and provide it as a build secret. Only the public Android configuration belongs in the APK. Both examples build debug packages. Use the same release signing identity for published packages.

```sh
podman build -t streamarr-firebase -f apps/client/Containerfile.android \
  --build-arg STREAMARR_PUSH=firebase \
  --secret id=google_services,src="$HOME/.config/streamarr/google-services.json" apps/client
mkdir -p dist/apks
podman run --rm -v "$PWD/dist/apks:/out:Z" streamarr-firebase
```

For [native development](https://github.com/luebke-dev/streamarr/tree/main/apps/client/native/android), run `yarn build:android` from `apps/client` after installing the locked dependencies in that directory and in `src-capacitor`. In `apps/client/src-capacitor/android` use `./gradlew -PstreamarrPush=direct :app:assembleDebug` or `./gradlew -PstreamarrPush=firebase :app:assembleDebug`. The latter needs the matching client configuration in the generated Android app directory for delivery. Without it, the debug build can exercise the fallback only.

To build the unsigned Play bundle, supply the Android client configuration from a private file outside the checkout. The build disables subscription management and checkout even if the server advertises them.

```sh
podman build -t streamarr-play -f apps/client/Containerfile.android \
  --build-arg STREAMARR_DISTRIBUTION=play --build-arg STREAMARR_PUSH=firebase \
  --build-arg APK_BUILD=release \
  --secret id=google_services,src="$HOME/.config/streamarr/google-services.json" apps/client
mkdir -p dist/play
podman run --rm --network none -v "$PWD/dist/play:/out:Z" streamarr-play
```

## Verify delivery

1. Install one variant on a test device, [sign in](../user-guide/android.md#connect-your-phone) and allow Android notifications. Use an account with gaming access for the game test.
2. Play a movie or episode on a second device using the same account. Confirm that the Android media controls refer to that device. Pause and resume, then stop playback. Check that the card clears.
3. Start a game on the other device. Look for its separate game session notification. A game should never replace a song or video on the media card.
4. For a Direct build, check that the WebSocket reconnects after a network change. For Firebase, check background delivery with the app installed and signed in.

## WebSocket and Firebase bridge { #self-hosted-streamarr-servers }

The Android client requests `GET /api/coordinator/sessions/push/media?local_device={device_id}` with its push authorization. Send the requesting device ID on every request. The response has a `sessions` array of media playing on the owner's other connected devices. It can also contain `sign_ins` alerts. Games use their separate notification.

For direct push, proxy the WebSocket upgrade and Authorization header for `/api/coordinator/sessions/push/ws`. Use HTTPS for the server. No Streamarr Link account or additional app is required.

The Firebase build uses `https://api.streamarr.luebke.dev/push` by default. The official bridge requires a [server linked to its owner's account](../administration/link.md). It works with Link Base, including when relay traffic is paused. Household members need no individual Link accounts or Google service-account keys. The limit is 500 messages accepted by FCM per registration token per UTC day. Short burst limits apply separately. The direct WebSocket path requires no Link account and uses no bridge quota.

For each wake the server signs a fresh request bound to the destination token. The bridge checks the binding, verifies server registration through Link and rejects reused requests. The Link registration check receives a one-time digest with the installation proof. The FCM token is sent to the bridge and Firebase only. The phone loads session details directly from Streamarr.

Override `STREAMARR_PUSH_BRIDGE_URL` in Compose or `global.pushBridgeUrl` in Helm to use another bridge authorised for the APK's Firebase project. Set it explicitly to an empty string to disable forwarding. Restart the backend and worker after changes.
