# Android game push

Both builds use the same Android app ID (`dev.luebke.streamarr`). Android automatically registers for media session updates at sign-in and for game session updates when the account has gaming access. Allow notifications in Android to see session cards. The direct build needs no Google configuration. Both builds require a reachable Streamarr API and Android notification permission.

The Streamarr API, Taskiq worker and scheduler must run the same code and use the same Redis and Lightrays configuration. The API queues explicit launches and stops immediately. The scheduler checks changes including device count, inactivity and sessions that ended on the game server once per minute. A missing push connection falls back to the existing session checks.

## Android builds

The Android debug workflow tests and builds the direct APK on pull requests. On `main` it also builds the Firebase APK. Set the GitHub Actions secret `ANDROID_GOOGLE_SERVICES_JSON` to the raw Android client JSON for `dev.luebke.streamarr`. The workflow passes it through a BuildKit secret mount. The resulting app includes the client configuration. Keep the Firebase service account on the bridge host only.

Both workflow artifacts are debug builds. For production, sign both variants with the same Android release key. The debug workflow has no access to a release keystore.

From the repository root, build and extract the direct APK.

```sh
podman build -t streamarr-direct -f frontend/Containerfile.android frontend
mkdir -p dist/apks
podman run --rm -v "$PWD/dist/apks:/out:Z" streamarr-direct
```

For the Firebase build, register the Android app ID in Firebase. Download the Android client configuration and provide it as a build secret. Only the public Android configuration belongs in the APK. Both examples build debug packages. Use the same release signing identity for published packages.

```sh
podman build -t streamarr-firebase -f frontend/Containerfile.android \
  --build-arg STREAMARR_PUSH=firebase \
  --secret id=google_services,src="$HOME/.config/streamarr/google-services.json" frontend
mkdir -p dist/apks
podman run --rm -v "$PWD/dist/apks:/out:Z" streamarr-firebase
```

For native development after the Capacitor sync, use `./gradlew -PstreamarrPush=direct :app:assembleDebug` or `./gradlew -PstreamarrPush=firebase :app:assembleDebug`. The latter needs the matching client configuration in the generated Android app directory for delivery. Without it, the debug build can exercise the fallback only.

## Self-hosted Streamarr servers

For direct push, proxy the WebSocket upgrade and Authorization header for `/api/lightrays/sessions/push/ws`. Use HTTPS for the server. No Streamarr Link account or additional app is required.

The Firebase build uses `https://api.streamarr.luebke.dev/push` by default. The official bridge is designed for all self-hosted users without a Link account, subscription or Google service-account key. The limit is 500 messages accepted by FCM per registration token per UTC day. Short burst limits apply separately. The direct WebSocket path uses no bridge quota.

Override `STREAMARR_PUSH_BRIDGE_URL` in Compose or `global.pushBridgeUrl` in Helm to use another bridge authorised for the APK's Firebase project. Set it explicitly to an empty string to disable forwarding. Restart the backend and worker after changes. All bridge replicas must use the same persistent Redis quota store.

## Operating the bridge

Enable the Firebase Cloud Messaging HTTP v1 API. Use a dedicated service account with permission to send FCM messages in the Android app's Firebase project. Keep its credentials outside the checkout. Ensure container UID 1001 can read the mounted credential.

```sh
export STREAMARR_FIREBASE_ACCOUNT="$HOME/.config/streamarr/firebase-service-account.json"
docker compose -f deployment/push-bridge/compose.yml up -d --build
curl -f http://127.0.0.1:8089/health
```

Route HTTPS POST requests for `/push/v1/wake` to the same path on port 8089. Set a small ingress body limit (8 KiB), preserve client IPs through trusted proxies, and disable request body logging. Use the public origin plus `/push` as the base URL. Keep the Redis store and health check private. Health checks verify Redis availability. Verify Google authorisation separately with a registered test device.

The bridge accepts only a device token, limits requests per client IP and token, and constructs a fixed, collapsible data message. The phone then fetches its own session cards over an authenticated connection to the home server. The device's read-only push credential expires with the configured refresh lifetime and rotates on re-registration. The server encrypts FCM tokens using a key derived from its secret. Treat Redis, backups and the service account as private. No game title, preview, account name, Streamarr credential or server URL belongs in an FCM message.
