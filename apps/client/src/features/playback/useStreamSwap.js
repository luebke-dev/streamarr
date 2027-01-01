import { logger } from 'src/shared/utils/logger'
import {
  seekPlayback as seekUnifiedPlayback,
  getPlaylistUrl,
  releaseStreamSession,
} from 'src/features/playback/usePlay'
import { onBeforeUnmount } from 'vue'

import { applyStreamSource } from './playbackSource'

// A seek outside the buffer, a quality change and a track switch replace
// the same Video.js source. Only the most recent request may publish it.
export function useStreamSwap({ state, uuid, readiness, onSwapError }) {
  const {
    videoJsPlayer,
    sessionId,
    currentMediaSourceId,
    playbackTargetOptions,
    streamInfo,
    isSeeking,
  } = state
  const { waitForHlsStreamReady, cancelStreamReadiness } = readiness
  let generation = 0
  function cancelStreamSwap() {
    generation++
    cancelStreamReadiness()
    isSeeking.value = false
  }
  onBeforeUnmount(cancelStreamSwap)

  // Check if a stream-relative position is within any client-buffered range
  function isPositionBuffered(targetPosition) {
    if (!videoJsPlayer.value) return false

    const buffered = videoJsPlayer.value.buffered()
    for (let i = 0; i < buffered.length; i++) {
      if (targetPosition >= buffered.start(i) - 2 && targetPosition <= buffered.end(i) + 2)
        return true
    }
    return false
  }

  // Safely abort in-flight HLS segment requests (guards against uninitialised VHS)
  function abortPendingHlsRequests() {
    try {
      const tech = videoJsPlayer.value?.tech?.({ IWillNotUseThisInPlugins: true })
      const mpc = tech?.vhs?.masterPlaylistController_
      if (mpc) {
        mpc.mainSegmentLoader_?.abort()
        mpc.audioSegmentLoader_?.abort()
      }
    } catch (e) {
      logger.debug('Could not abort pending HLS requests:', e)
    }
  }

  // Swap the active stream source by requesting a new transcode at the
  // given position with the given options. Returns true on success.
  async function swapStreamSource({ position, options, label, persistAudioTrack = true }) {
    cancelStreamSwap()
    const request = generation
    isSeeking.value = true
    const oldSessionId = sessionId.value
    const item = uuid.value
    const stale = () =>
      request !== generation || item !== uuid.value || oldSessionId !== sessionId.value

    let candidate
    try {
      const seekOptions = {
        ...playbackTargetOptions.value,
        ...options,
      }
      const limits = streamInfo.value?.client_capabilities
      if (limits?.max_resolution) seekOptions.client_max_resolution = limits.max_resolution
      if (limits?.max_bitrate) seekOptions.client_max_bitrate = limits.max_bitrate
      const seekResponse = await seekUnifiedPlayback(item, position, oldSessionId, seekOptions)
      candidate = seekResponse
      if (stale()) return false

      const newPlayToken = seekResponse.token
      const newSessionId = seekResponse.session_id

      // Stop old playback immediately (BEFORE waiting for new playlist)
      if (videoJsPlayer.value) {
        videoJsPlayer.value.pause()
        abortPendingHlsRequests()
      }

      // Wait until the NEW playlist is actually servable.
      // Do NOT update refs yet — keep the old session identifiers valid until
      // the new playlist is confirmed servable.
      const playlistReady = await waitForHlsStreamReady(newSessionId, newPlayToken)

      if (stale()) return false
      if (!playlistReady) {
        logger.warn(`[${label}] Stream not ready, aborting swap`)
        onSwapError?.(label)
        return false
      }

      applyStreamSource(state, seekResponse, {
        position,
        source: options?.media_source_id || currentMediaSourceId.value,
        preserveAudio: !persistAudioTrack,
      })
      candidate = null
      const newPlaylistUrl = getPlaylistUrl(newSessionId, newPlayToken)

      if (videoJsPlayer.value) {
        // Clear any previous error state so the player accepts a new source
        if (videoJsPlayer.value.error()) {
          videoJsPlayer.value.error(null)
        }

        videoJsPlayer.value.src({
          src: newPlaylistUrl,
          type: 'application/x-mpegURL',
        })

        videoJsPlayer.value.play().catch((e) => {
          logger.warn('Autoplay prevented:', e)
        })
      }
      return true
    } catch (error) {
      if (!stale()) {
        logger.error(`${label} swap failed:`, error)
        if (candidate) onSwapError?.(label)
      }
      return false
    } finally {
      if (request === generation) isSeeking.value = false
      // A replacement session may be allocated after the user has left.
      const id = candidate?.session_id
      if (id && id !== oldSessionId && id !== sessionId.value && candidate.token) {
        void releaseStreamSession(id, candidate.token)
      }
    }
  }

  return {
    isPositionBuffered,
    cancelStreamSwap,
    swapStreamSource,
  }
}
