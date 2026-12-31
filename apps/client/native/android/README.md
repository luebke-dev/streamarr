# Streamarr for Android

The Capacitor app uses the shared Quasar frontend. Media3 plays films and episodes under the same controls used on desktop and in the browser. Games use native WebRTC with an EGL surface under the shared touch controls. The app falls back to WebView WebRTC if native negotiation fails. If the first frame times out after negotiation, the next attempt uses WebView. The Android plugin manages orientation, immersive mode and screen wakefulness during a game.

## Debug build

From `apps/client`, use JDK 21, the Android SDK for API 36, build tools 34 and 35, Node 22 and Yarn Classic. Set ANDROID_HOME and JAVA_HOME before building.

```sh
yarn install --frozen-lockfile
(cd src-capacitor && yarn install --frozen-lockfile)
yarn build:android
cd src-capacitor/android
./gradlew -PstreamarrPush=direct :streamarr-capacitor-player:testDebugUnitTest :app:assembleDebug
```

The first `yarn build:android` generates the native project with the locked Capacitor version. Later builds sync the existing project. Neither step changes the dependency manifests or lockfiles.

For the Direct and Firebase APKs and the separate Google Play bundle, see [Android builds](../../../../docs/docs/developer-guide/android-push.md#android-builds). Play uses Firebase and omits checkout. See [release signing and track selection](../../../../docs/docs/developer-guide/releases.md#google-play) before uploading. The Capacitor sync hook runs `native/android/shell/prepare.sh`. Edit the source templates and the local `streamarr-player` plugin. Capacitor can regenerate the Android project.

Install the debug APK on a connected test device from src-capacitor/android. The Android application ID is `dev.luebke.streamarr`. Earlier previews used a different ID. Android installs this build alongside them and requires a fresh sign-in. Back up any local data before removing an older preview. Future updates require the same signing key and a compatible version code.

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## Device checks

- Connect a controller, wait for the controls to fade and press **A**. Check that playback toggles once, then use **X** for tracks, **Y** for chapters and **LT** or **RT** for adjacent episodes.
- Play an episode, double-tap each side to seek, switch tracks and press Home during playback to check picture-in-picture on supported devices.
- Download an episode and check playback with the network disconnected.
- Launch a game and check landscape mode, simultaneous touch input and independent stick, bumper and trigger events. Check the decoder in the debug overlay. Native playback shows Android alongside the decoder name when reported. Rumble requires a controller vibrator exposed by Android.
- Press Back in a game and check the disconnect choices. Keep the game active, rejoin and then end it. Verify the screen orientation and system bars are restored.
- Play a local song on the device. Check the system media card, track change and queue controls. Stop the song, then check remote playback controls for another signed-in device on the same account.
