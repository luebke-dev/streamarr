/**
 * Type definitions for the player plugin.
 *
 * Documentation as much as types: this file is the one place that says what the web layer
 * may send and what it will receive, and `PlaybackRequest.kt` / `PlayerEngine.kt` on the
 * Android side are written against exactly these names.
 */

/** A stream the interface already resolved against `/api/v1/play/{id}`. */
export interface PlaybackStream {
  /** Direct file (`/api/v1/stream/file?token=…`) or HLS manifest (`…/playlist.m3u8`). */
  url: string
  /** `video/mp4`, `application/x-mpegURL`, … — inferred from the URL when omitted. */
  mimeType?: string
  /**
   * Sent with every request the player makes (playlist, segments, keys).
   *
   * Not optional in practice: HLS segment URLs inside the playlist do not carry the stream
   * token that the playlist URL itself carries, so without `Authorization` the first segment
   * answers 401.
   */
  headers?: Record<string, string>
  /** Start position in seconds: the stored resume position, or 0 for "start over". */
  startPosition?: number
  /** Shown in the media session and lock-screen notification. */
  title?: string
  streamOffset?: number
  mediaDuration?: number
  videoVolume?: number
  startPaused?: boolean
  gameOverlay?: boolean
  artworkUrl?: string
  itemGuid?: string
  isLive?: boolean
  isTranscode?: boolean
  /**
   * An external subtitle as a `data:` URL, already fetched by the web layer.
   *
   * The subtitle endpoint authenticates with the *user* token, the player carries the *stream*
   * token; one data source cannot send two `Authorization` headers. Subtitles are small, so the
   * text is inlined instead of opening a second credential path.
   */
  subtitleDataUrl?: string
  /** Language tag for the side-loaded subtitle, e.g. `de`. */
  subtitleLanguage?: string | null
}

/** The `player:started` payload, identical in shape to the desktop shell's. */
export interface PlaybackSummary {
  item_guid: string | null
  url: string
  mime_type: string
  start_position: number
  is_resuming: boolean
  is_transcode: boolean
  fullscreen: boolean
  notices: unknown[]
}

/** What the current player knows, for an interface that reloaded mid-playback. */
export interface PlayerState {
  position: number
  duration: number
  paused: boolean
  ended: boolean
  loaded: boolean
  buffered_seconds: number
  rate: number
  tracks_revision: number
}

export interface PlayerTrack {
  id: number
  label: string
  language: string | null
  codec: string | null
  /** A sidecar subtitle file rather than a track inside the container. */
  external: boolean
  selected: boolean
}

export interface PlayerTracks {
  video: PlayerTrack[]
  selectedVideo: number | null
  audio: PlayerTrack[]
  subtitles: PlayerTrack[]
  selectedAudio: number | null
  selectedSubtitle: number | null
}

/** Measured from MediaCodec and the display — not from the WebView. */
export interface PlayerCapabilities {
  video_codecs: string[]
  audio_codecs: string[]
  containers: string[]
  max_resolution: string | null
  hdr_supported: boolean
  display_width?: number
  display_height?: number
  source: 'android'
}

/**
 * One downloaded media item on the device.
 *
 * Keyed by media guid, not by title: titles contain characters a file system rejects, and a
 * renamed title would orphan the file.
 */
export interface OfflineDownload {
  mediaGuid: string
  path: string
  bytes: number
}

/** `null` hands the choice back to Media3; `'off'` disables subtitles. */
export type TrackSelection =
  | { type: 'audio' | 'video'; trackId: number | null }
  | { type: 'subtitle'; trackId: number | null | 'off' }

export interface MediaVolume {
  step: number
  max: number
  fixed: boolean
}

export interface StreamarrPlayerPlugin {
  setGameMode(options: { enabled: boolean }): Promise<void>
  gameBatteryAccess(): Promise<void>
  webGameReady(options: { ready: boolean }): Promise<void>
  gameRumble(options: { strength: number; duration: number; phone?: boolean }): Promise<void>
  gameRtc(options: {
    id: string
    action: 'open'
    sdp: string
    iceServers: Array<{ urls: string | string[]; username?: string; credential?: string }>
  }): Promise<{ sdp: string }>
  gameRtc(options: { id: string; action: 'stats' }): Promise<{ rows: Record<string, unknown>[] }>
  gameRtc(
    options: { id: string } & (
      | { action: 'ice'; candidate: string; sdpMLineIndex: number; sdpMid?: string | null }
      | { action: 'send'; message: string }
      | { action: 'close' }
    ),
  ): Promise<void>
  capabilities(): Promise<PlayerCapabilities>
  load(stream: PlaybackStream): Promise<PlaybackSummary>
  state(): Promise<PlayerState>
  stop(): Promise<{ position: number }>
  playbackExtras(options: Record<string, unknown>): Promise<void>
  enterVideoPip(): Promise<{ active: boolean }>
  videoMetrics(): Promise<
    { mediaVolume: MediaVolume; pipSupported: boolean } & Record<string, unknown>
  >
  videoProperty(
    options:
      | { name: 'mute'; value: boolean }
      | { name: 'speed' | 'brightness' | 'panscan'; value: number },
  ): Promise<void>
  mediaVolume(options: { step?: number; percent?: number }): Promise<MediaVolume>
  toggleFullscreen(): Promise<{ fullscreen: boolean }>
  setPaused(options: { paused: boolean }): Promise<void>
  seek(options: { seconds: number; relative?: boolean }): Promise<void>
  setTrack(selection: TrackSelection): Promise<void>
  tracks(): Promise<PlayerTracks>

  /**
   * Downloads one item into app storage.
   *
   * Resolves as soon as the transfer starts; progress arrives as `download:*` events. The
   * signed `download_url` from the server's offline manifest is what to pass — a play token
   * expires, a manifest URL is meant for exactly this.
   */
  download(options: {
    mediaGuid: string
    url: string
    headers?: Record<string, string>
  }): Promise<{ started: boolean }>
  downloads(): Promise<{ items: OfflineDownload[] }>
  deleteDownload(options: { mediaGuid: string }): Promise<{ deleted: boolean }>
  /** Local path for a downloaded item, or `null`. Play it with a `file://` URL. */
  localFile(options: { mediaGuid: string }): Promise<{ path: string | null }>
  addListener(
    eventName:
      | 'game:rtc'
      | 'game:pad'
      | 'player:started'
      | 'player:loaded'
      | 'player:state'
      | 'player:seek'
      | 'player:pad'
      | 'media:volume'
      | 'player:ended'
      | 'player:stopped'
      | 'player:error'
      | 'download:progress'
      | 'download:done'
      | 'download:error',
    listener: (payload: Record<string, unknown>) => void,
  ): Promise<{ remove: () => Promise<void> }>
}
