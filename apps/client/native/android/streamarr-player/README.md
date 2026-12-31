# StreamarrPlayer

This local Capacitor plugin connects Streamarr to Android Media3. The shared player adapter in [nativePlayerCapacitor.js](../../../src/platform/android/nativePlayerCapacitor.js) forwards playback requests and subscribes to native events.

PlayerEngine manages the player and media session. PlayerSurface places the Media3 view, including subtitles, beneath the transparent WebView. The shared player handles touch gestures, gamepad shortcuts, track selection and transport controls. PlaybackService exposes the active session to Android. The toolbar and MainActivity use the same PiP transition. Only an explicit tap can move a paused video into a floating window. DownloadStore manages offline files.

`AudioSessionPlayer` exposes the shared music player to Android media controls. `RemoteMedia` handles playback on other devices. Game sessions have their own notifications. See the [Android user guide](../../../../../docs/docs/user-guide/android.md).

PlaybackWindow changes the activity window for an active game and restores its previous settings on exit. GamePeer owns the receive-only WebRTC connection, audio, video surface and input data channel. The shared Coordinator client owns signalling, ICE server configuration, input messages, statistics and the WebView fallback.

GamePad forwards controller state to the active player. During a game it always targets the game, including when a companion video is playing. During normal video playback the shared reader consumes Android events and skips browser polling. The game restores touch controls when the controller disconnects. Vibration targets the active input device.

See the [Android build guide](../README.md) for the debug build, Kotlin tests and device checks.
