# Lightrays

Lightrays is Streamarr’s Rust service for media delivery and game streaming.
It serves authorized file ranges, runs FFmpeg and FFprobe, and extracts
Chromaprint fingerprints. For games it runs a Wayland compositor and streams
video, audio and input over WebRTC using GStreamer.

## Getting started

The [Streamarr Compose stack](../../docs/docs/getting-started/installation.md)
includes one host. Use **Administration → Lightrays** to choose its tasks
and GPUs. Media-only hosts need no Docker socket. Keep the management API
private and give each host its own signing key.

- [Configure a host or add another one](../../docs/docs/administration/lightrays.md)
- [Enable game containers](../../docs/docs/getting-started/installation.md#game-containers)
  and [configure game profiles](../../docs/docs/administration/game-streaming.md)
- [Play a game and use the controls](../../docs/docs/user-guide/games.md)

## Development

- [Build the service and configure a standalone runner](../../docs/docs/developer-guide/lightrays.md)
- [HTTP API, signaling, authentication and metrics](../../docs/docs/developer-guide/lightrays-api.md)
- [WebRTC clients, input and connection recovery](../../docs/docs/developer-guide/lightrays-streaming.md)
- [GPU encoding and diagnostics](../../docs/docs/developer-guide/lightrays-encoding.md)

[MIT license](../../LICENSE).
