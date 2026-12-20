# Streamarr for Android

The Capacitor app uses the shared Quasar frontend. Media3 plays films and episodes. Games use native WebRTC with an EGL surface under the shared touch controls. The app falls back to WebView WebRTC if native negotiation fails. If the first frame times out after negotiation, the next attempt uses WebView. The Android plugin manages orientation, immersive mode and screen wakefulness during a game.

## Debug build

From the frontend directory, use JDK 21, the Android SDK for API 35, build tools 34 and 35, Node and Yarn Classic. Set ANDROID_HOME and JAVA_HOME before building.

```sh
yarn install --frozen-lockfile
(cd src-capacitor && yarn install --frozen-lockfile)
./node_modules/.bin/quasar build -m capacitor -T android --skip-pkg
cd src-capacitor/android
./gradlew assembleDebug :streamarr-capacitor-player:testDebugUnitTest
```

The Capacitor sync hook runs android-resources/prepare.sh. Edit the source templates and the local streamarr-player plugin. Capacitor can regenerate the Android project.

Install the debug APK on a connected test device from src-capacitor/android. The Android application ID is `dev.luebke.streamarr`. Earlier previews used a different ID. Android installs this build alongside them and requires a fresh sign-in. Back up any local data before removing an older preview. Future updates require the same signing key and a compatible version code.

```sh
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

## Device checks

- Play an episode, double-tap each side to seek, switch tracks and press Home during playback to check picture-in-picture on supported devices.
- Download an episode and check playback with the network disconnected.
- Launch a game and check landscape mode, simultaneous touch input and independent stick, bumper and trigger events. Check the decoder in the debug overlay. Native playback shows Android alongside the decoder name when reported. Rumble requires a controller vibrator exposed by Android.
- With game controls hidden, press Back to show them. Press Back again to leave. Verify session teardown and restoration of orientation and system bars.
