# StreamarrPlayer

This local Capacitor plugin connects Streamarr to Android Media3. The shared player adapter in src/services/nativePlayerCapacitor.js forwards playback requests and subscribes to native events.

PlayerEngine manages the player and media session. PlayerSurface hosts native controls and seek gestures. PlaybackService exposes the active session to Android. MainActivity calls PipSupport when the user leaves during playback. DownloadStore manages offline files.

GameWindow changes the activity window for an active game and restores its previous settings on exit. Game video and input remain in the shared Lightrays client.

See the [Android build guide](../README.md) for the debug build, Kotlin tests and device checks.
