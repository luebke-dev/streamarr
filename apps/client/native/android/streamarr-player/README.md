# StreamarrPlayer

This local Capacitor plugin connects Streamarr to Android Media3. The shared player adapter in [nativePlayerCapacitor.js](../../../src/platform/android/nativePlayerCapacitor.js) forwards playback requests and subscribes to native events.

PlayerEngine manages the player and media session. PlayerSurface hosts native controls and seek gestures. PlaybackService exposes the active session to Android. MainActivity calls PipSupport when the user leaves during playback. DownloadStore manages offline files.

`AudioSessionPlayer` exposes the shared music player to Android media controls. `RemoteMedia` handles playback on other devices. Game sessions have their own notifications. See the [Android user guide](../../../../../docs/docs/user-guide/android.md).\n\nGameWindow changes the activity window for an active game and restores its previous settings on exit. GamePeer owns the receive-only WebRTC connection, audio, video surface and input data channel. The shared Coordinator client owns signalling, ICE server configuration, input messages, statistics and the WebView fallback.

GamePad reads Android controller events during game mode. The shared client switches from browser polling to native input on the first controller event and restores touch controls on disconnect. Vibration targets the active input device.

See the [Android build guide](../README.md) for the debug build, Kotlin tests and device checks.
