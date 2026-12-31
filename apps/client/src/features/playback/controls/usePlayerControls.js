import { logger } from 'src/shared/utils/logger'
import { checkPositionAvailable } from 'src/features/playback/usePlay'

/**
 * Base transcode profile requested for every stream (re)start — seek, audio
 * track switch, quality switch and initial play must all request the same
 * codecs so the stream characteristics don't change between them.
 */
export const DEFAULT_TRANSCODE_OPTIONS = {
  video_codec: 'h264',
  audio_codec: 'aac',
  audio_bitrate: '128k',
}

export function transcodeResolution(height) {
  return 2 * Math.round((height * 8) / 9) + 'x' + height
}

/**
 * Handlers wired into <BrowserPlaybackAdapter>: seek, audio-track switch,
 * quality switch, play/pause, mute, volume, fullscreen.
 *
 * The handlers delegate stream re-encoding to swapStreamSource (from
 * useStreamSwap) and otherwise drive the Video.js player directly.
 *
 * 3-tier seek strategy:
 *   1. Client buffer covers position → instant seek (no network)
 *   2. Server has the segment       → let Video.js fetch it
 *   3. Neither                       → start a new transcode
 *
 * Args (all reactive refs unless noted):
 *   - videoJsPlayer
 *   - playerWrapperRef          DOM element used for fullscreen
 *   - isPlaying, isSeeking
 *   - transcodeStartPosition
 *   - currentAudioTrackIndex, currentMediaSourceId, directStreamUrl
 *   - sessionId, playToken
 *   - swapStreamSource          from useStreamSwap
 *   - isPositionBuffered        from useStreamSwap (Tier-1 seek check)
 *
 * Returns: { handleSeek, handleAudioTrackChange, handleQualityChange,
 *            togglePlayPause, toggleMute, setVolume, toggleFullscreen }
 */
export function usePlayerControls({
  videoJsPlayer,
  playerWrapperRef,
  isPlaying,
  isSeeking,
  transcodeStartPosition,
  currentAudioTrackIndex,
  currentMediaSourceId,
  streamInfo,
  directStreamUrl,
  sessionId,
  playToken,
  swapStreamSource,
  isPositionBuffered,
}) {
  // Keep the accepted output on a new seek/audio session. Choosing a source
  // explicitly releases that pin so the server can negotiate its full size.
  function restartOptions(level) {
    const options = { ...DEFAULT_TRANSCODE_OPTIONS }
    const source = level?.file_guid || currentMediaSourceId.value
    if (source) options.media_source_id = source
    if (currentAudioTrackIndex.value != null) options.audio_track = currentAudioTrackIndex.value
    const resolution = level
      ? level.source === 'transcode' && transcodeResolution(level.height)
      : streamInfo.value?.transcoding?.resolution
    if (resolution) options.resolution = resolution
    return options
  }

  async function handleSeek(position) {
    if (isSeeking.value) return

    if (directStreamUrl.value) {
      if (videoJsPlayer.value) {
        videoJsPlayer.value.currentTime(position)
      }
      return
    }

    isSeeking.value = true
    try {
      // --- Tier 1: Check client buffer ---
      const streamRelativePosition = position - transcodeStartPosition.value

      if (streamRelativePosition >= 0 && isPositionBuffered(streamRelativePosition)) {
        logger.debug(
          `[Seek] Tier 1 — client buffered, seeking to ${streamRelativePosition}s (absolute: ${position}s)`,
        )
        if (videoJsPlayer.value) {
          videoJsPlayer.value.currentTime(streamRelativePosition)
        }
        return
      }

      // --- Tier 2: Check server availability ---
      if (streamRelativePosition >= 0 && sessionId.value && playToken.value) {
        try {
          const check = await checkPositionAvailable(
            sessionId.value,
            playToken.value,
            position,
            transcodeStartPosition.value,
          )
          if (check.available) {
            logger.debug(
              `[Seek] Tier 2 — server has segment ${check.segment_index}, seeking to ${check.stream_position}s`,
            )
            if (videoJsPlayer.value) {
              videoJsPlayer.value.currentTime(check.stream_position)
            }
            return
          }
          logger.debug(
            `[Seek] Tier 2 — server does not have segment (reason: ${check.reason}), falling through to new transcode`,
          )
        } catch (e) {
          logger.warn('[Seek] Tier 2 check failed, falling through:', e)
        }
      }

      // --- Tier 3: Start new transcode ---
      logger.debug(`[Seek] Tier 3 — starting new transcode at ${position}s`)

      await swapStreamSource({ position, options: restartOptions(), label: 'Seek' })
    } finally {
      isSeeking.value = false
    }
  }

  // Audio track change — retranscode at current position with the new audio track
  async function handleAudioTrackChange(audioTrackIndex) {
    logger.debug('[AudioTrack] handleAudioTrackChange called with index:', audioTrackIndex)
    if (isSeeking.value) {
      logger.debug('[AudioTrack] Skipped — already seeking')
      return
    }

    // Persist audio track selection for future seeks
    currentAudioTrackIndex.value = audioTrackIndex

    const currentStreamPos = videoJsPlayer.value ? videoJsPlayer.value.currentTime() : 0
    const absolutePosition = transcodeStartPosition.value + currentStreamPos

    logger.debug(
      `[AudioTrack] Switching to audio track ${audioTrackIndex} at position ${absolutePosition}s`,
    )

    await swapStreamSource({
      position: absolutePosition,
      options: restartOptions(),
      label: 'AudioTrack',
      persistAudioTrack: false,
    })
  }

  // Quality change from BrowserPlaybackAdapter
  async function handleQualityChange(level) {
    if (isSeeking.value || level.is_available === false) return
    if (level.source === 'transcode' ? !level.height : !level.file_guid) return

    await swapStreamSource({
      position: transcodeStartPosition.value + (videoJsPlayer.value?.currentTime() || 0),
      options: restartOptions(level),
      label: level.file_guid ? 'MediaSource' : 'Quality',
    })
  }

  function togglePlayPause() {
    if (!videoJsPlayer.value) return
    if (isPlaying.value) {
      videoJsPlayer.value.pause()
    } else {
      videoJsPlayer.value.play()
    }
  }

  function toggleMute(muted) {
    if (videoJsPlayer.value) {
      videoJsPlayer.value.muted(muted)
    }
  }

  function setVolume(volume) {
    if (videoJsPlayer.value) {
      videoJsPlayer.value.volume(volume)
    }
  }

  // Toggle fullscreen using the native browser Fullscreen API so that the
  // player truly covers the whole screen rather than just the layout area.
  function toggleFullscreen() {
    const el = playerWrapperRef.value
    if (!el) return

    if (!document.fullscreenElement) {
      const request =
        el.requestFullscreen ||
        el.webkitRequestFullscreen ||
        el.mozRequestFullScreen ||
        el.msRequestFullscreen
      if (request) request.call(el)
    } else {
      const exit =
        document.exitFullscreen ||
        document.webkitExitFullscreen ||
        document.mozCancelFullScreen ||
        document.msExitFullscreen
      if (exit) exit.call(document)
    }
  }

  return {
    handleSeek,
    handleAudioTrackChange,
    handleQualityChange,
    togglePlayPause,
    toggleMute,
    setVolume,
    toggleFullscreen,
  }
}
