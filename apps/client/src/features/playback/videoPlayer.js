import { defineStore } from 'pinia'

// Keep the DOM player on the page. Store the transport state shared by the
// controls, remote commands and party sync for just the current title.
function playbackState() {
  return {
    // Playback lifecycle
    status: '', // 'streamable', 'downloading', 'no-release', 'error', ...
    errorMessage: '',

    // Streaming session
    sessionId: '',
    playToken: '',
    directStreamUrl: '',
    playbackTargetOptions: {},

    // Positions / timing
    transcodeStartPosition: 0, // Position where the current transcode started
    streamPosition: 0, // Current position within the active stream
    videoDuration: 0, // Real duration of the full media (from metadata)
    duration: 0, // Duration reported by the player for the current source
    bufferedAmount: 0,

    // Player status flags
    isPlaying: false,
    isSeeking: false,

    // Track selection (single source of truth)
    trackPreferences: null,
    currentAudioStreamIndex: null, // ffmpeg audio stream index (-map 0:a:N)
    currentMediaSourceId: null, // Selected MediaFile GUID

    // Track lists loaded from the unified streams API (owned by useMediaTracks)
    audioTracks: [],
    subtitleTracks: [],
    qualityLevels: [],
  }
}

export const useVideoPlayerStore = defineStore('videoPlayer', {
  state: () => ({
    ...playbackState(),
    _seekHandler: null,
    _startPlaybackHandler: null,
  }),

  getters: {
    hasError: (state) => state.status === 'error',
    // Real (absolute) playback position = transcode offset + stream position
    realPosition: (state) => state.transcodeStartPosition + state.streamPosition,
  },

  actions: {
    registerPlayer({ seek, startPlayback }) {
      this._seekHandler = seek
      this._startPlaybackHandler = startPlayback
      return () => {
        if (this._startPlaybackHandler === startPlayback) this.$reset()
      }
    },

    /** Seek to an absolute position; delegates to the registered handler. */
    seek(position) {
      return this._seekHandler ? this._seekHandler(position) : undefined
    },

    /** Start playback; delegates to the registered handler. */
    startPlayback() {
      return this._startPlaybackHandler ? this._startPlaybackHandler() : undefined
    },

    // A route change reuses the same controls for the new title.
    reset() {
      Object.assign(this, playbackState())
    },
  },
})
