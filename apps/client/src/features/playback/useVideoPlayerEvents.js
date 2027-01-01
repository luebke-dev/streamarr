import { ref, onUnmounted, toRaw, watch } from 'vue'
import { bindHlsAuth } from './hlsAuth'
import { getPlaylistUrl, getTrickplayManifest } from 'src/features/playback/usePlay'
import { logger } from 'src/shared/utils/logger'
import { realPlayerTime, timelineOffset } from 'src/features/playback/progress/playbackPosition'

/**
 * Bundles the @mounted / @ready / @timeupdate / @ended / @pause handlers
 * for the Video.js player. Encapsulates the wiring between vjsPlayer
 * events and the surrounding app state (websocket status broadcast,
 * party sync, viewing-history updates, sprite-thumbnails setup,
 * resume-position restore, episode auto-advance).
 *
 * Consumes Pinia store refs and the viewing-progress composable directly.
 * Status publication is shared with the native renderer.
 */
export function useVideoPlayerEvents({
  videoJsPlayer,
  playerState,
  videoElement,
  playToken,
  sessionId,
  playbackRefs,
  progress,
  playbackStatus,
  contentType,
  uuid,
  partySync,
  onPlayerError,
  setupMediaSession,
  navigationReady,
  onPlaybackFinished,
  onCompleted,
  shouldAutoAdvanceOnEnded,
  playNextEpisode,
}) {
  const { streamPosition, transcodeStartPosition, bufferedAmount, isPlaying, duration, videoDuration } = playbackRefs
  const { lastPosition, updateProgress, reportPlaybackStarted } = progress

  // Trickplay manifest for the seek-bar preview. Rendered by our own controls
  // (the player runs with `controls: false`), so it is exposed as state rather
  // than fed to a video.js plugin.
  const trickplayManifest = ref(null)
  const TRICKPLAY_POLL_INTERVAL_MS = 5000
  // Generation runs at roughly 30-60x realtime, so a feature-length film needs
  // a few minutes' worth of polling before its last sheet lands.
  const TRICKPLAY_MAX_ATTEMPTS = 120 // ~10 minutes, then stop asking
  let trickplayTimer = null
  let disposed = false

  function cancelTrickplayPolling() {
    if (trickplayTimer) {
      clearTimeout(trickplayTimer)
      trickplayTimer = null
    }
  }

  /** Seconds of the timeline the manifest's sprite sheets actually cover. */
  function coveredSeconds(manifest) {
    const sheets = manifest.sprites || []
    if (!sheets.length) return 0
    const perSheet = (manifest.columns || 10) * (manifest.rows || 10)
    const last = sheets[sheets.length - 1]
    return last.end_seconds ?? sheets.length * perSheet * (manifest.interval_seconds || 10)
  }

  async function setupTrickplaySprites(attempt = 0) {
    cancelTrickplayPolling()
    if (!sessionId.value || !playToken.value) return

    const forSession = sessionId.value
    const token = playToken.value
    const current = () => sessionId.value === forSession && playToken.value === token && !disposed
    const pollAgain = (nextAttempt) => {
      if (nextAttempt <= TRICKPLAY_MAX_ATTEMPTS) {
        trickplayTimer = setTimeout(
          () => setupTrickplaySprites(nextAttempt),
          TRICKPLAY_POLL_INTERVAL_MS,
        )
      } else {
        logger.debug('Stopped polling for trickplay sprites.')
      }
    }

    try {
      const manifest = await getTrickplayManifest(forSession, token)
      // The session may have been swapped while the request was in flight.
      if (!current()) return

      if (!manifest.ready || !manifest.sprites?.length) {
        // The sprites are rendered by a sibling container that starts together
        // with playback, so the first manifest is normally still empty. Without
        // this retry we would ask exactly once — at the one moment the answer is
        // guaranteed to be "not yet" — and never show a thumbnail.
        pollAgain(attempt + 1)
        return
      }

      // Show what exists already, but keep polling: FFmpeg writes one sheet per
      // 100 frames, so an early manifest covers only the start of the timeline
      // and the tail of the seek bar would stay blank forever.
      trickplayManifest.value = manifest

      const runtime = videoDuration.value || duration.value || 0
      if (manifest.complete === false || (manifest.complete == null && (!runtime || coveredSeconds(manifest) < runtime))) {
        pollAgain(attempt + 1)
      }
    } catch (error) {
      if (current() && (!error.response || error.response.status >= 500)) pollAgain(attempt + 1)
      logger.debug('Failed to load the trickplay manifest:', error.message)
    }
  }

  function onPlayerMounted({ video, player: vjsPlayer, state }) {
    videoJsPlayer.value = vjsPlayer
    playerState.value = state
    videoElement.value = video

    bindHlsAuth(vjsPlayer, () => {
      const id = sessionId.value
      if (!id || id === 'direct' || !playToken.value) return null
      return { url: getPlaylistUrl(id, playToken.value), token: playToken.value }
    })

    setupTrickplaySprites()

    // Wire Party host poller + inbound sync watcher
    partySync.attachToPlayer(vjsPlayer)

    // A ready player can sit at frame zero indefinitely when the browser
    // blocks autoplay. Only announce the session once playback actually starts.
    let started = false
    let paused = false
    vjsPlayer.on('playing', () => {
      if (disposed || toRaw(videoJsPlayer.value) !== toRaw(vjsPlayer)) return
      const position = realPlayerTime(vjsPlayer, transcodeStartPosition, videoDuration.value)
      const mediaDuration = videoDuration.value || vjsPlayer.duration() || duration.value
      playbackStatus.publish({
        isPlaying: true,
        position,
        duration: mediaDuration,
        volume: state.muted ? 0 : state.volume,
      })
      if (!started) reportPlaybackStarted?.(position, mediaDuration)
      else if (paused) updateProgress(position, mediaDuration, { eventName: 'resume' })
      started = true
      paused = false
    })

    vjsPlayer.on('play', () => {
      isPlaying.value = true
      partySync.pushPlayerState(vjsPlayer, true)
    })

    vjsPlayer.on('pause', () => {
      if (disposed || toRaw(videoJsPlayer.value) !== toRaw(vjsPlayer)) return
      isPlaying.value = false
      if (vjsPlayer.ended?.()) return
      const position = realPlayerTime(vjsPlayer, transcodeStartPosition, videoDuration.value)
      const mediaDuration = videoDuration.value || vjsPlayer.duration() || duration.value
      if (!started && !position) return
      paused = true
      updateProgress(position, mediaDuration, { isPaused: true })
      playbackStatus.publish({
        isPlaying: false,
        position,
        duration: mediaDuration,
        volume: state.muted ? 0 : state.volume,
      })
      partySync.pushPlayerState(vjsPlayer, false)
    })

    vjsPlayer.on('seeked', () => {
      if (disposed || toRaw(videoJsPlayer.value) !== toRaw(vjsPlayer)) return
      if (started) {
        const position = realPlayerTime(vjsPlayer, transcodeStartPosition, videoDuration.value)
        const mediaDuration = videoDuration.value || vjsPlayer.duration() || duration.value
        updateProgress(position, mediaDuration, { eventName: 'seek', isPaused: vjsPlayer.paused() })
        lastPosition.value = position
      }
      partySync.pushPlayerState(vjsPlayer, !vjsPlayer.paused())
    })

    vjsPlayer.on('error', () => {
      if (disposed || toRaw(videoJsPlayer.value) !== toRaw(vjsPlayer)) return
      onPlayerError?.(vjsPlayer.error())
    })

    // Track buffered amount for progress bar
    vjsPlayer.on('progress', () => {
      if (vjsPlayer.buffered().length > 0) {
        bufferedAmount.value = vjsPlayer.buffered().end(vjsPlayer.buffered().length - 1)
      }
    })
  }

  function onPlayerReady() {
    // A transcode that starts at `start_position` already begins at the resume
    // point, so seeking to the absolute position again would skip that much
    // content a second time - the player then reported positions far beyond the
    // media length and the resume point landed past the end of the episode.
    const mediaDuration = videoDuration.value || duration.value || 0
    const playerDuration = videoJsPlayer.value.duration?.() || 0
    const offset = timelineOffset(playerDuration, mediaDuration, transcodeStartPosition)
    if (offset !== transcodeStartPosition.value) {
      // Keep the rest of the app in step with what the player actually plays.
      transcodeStartPosition.value = offset
    }
    const seekTarget = offset > 0 ? 0 : lastPosition.value
    if (seekTarget > 0 && videoJsPlayer.value.readyState() >= 1) {
      videoJsPlayer.value.currentTime(seekTarget)
    } else if (seekTarget > 0) {
      videoJsPlayer.value.one('loadedmetadata', () => {
        videoJsPlayer.value.currentTime(seekTarget)
      })
    }

    setupMediaSession()

    // Late joiner: request current state from host after player is ready
    partySync.requestLateJoinerSync()
  }

  function onTimeUpdate() {
    // Use playerState from mounted event
    if (!playerState.value || videoJsPlayer.value?.ended?.()) return

    try {
      const currentTime = playerState.value.currentTime || 0
      let playerDuration = playerState.value.duration

      // Update stream position for custom controls
      streamPosition.value = currentTime

      if (!playerDuration || !isFinite(playerDuration) || playerDuration === 0) {
        playerDuration = videoDuration.value
      }

      if (playerDuration > 0) {
        duration.value = playerDuration

        // Absolute position: a partial transcode needs its offset, a full-length
        // stream must not get one (that double-counted the resume point and wrote
        // positions beyond the media length).
        const mediaDuration = videoDuration.value || duration.value || 0
        const realPosition = realPlayerTime(
          {
            currentTime: () => currentTime,
            duration: () => playerDuration,
          },
          transcodeStartPosition,
          mediaDuration,
        )

        playbackStatus.publish({
          isPlaying: Boolean(playerState.value.playing),
          position: realPosition,
          volume: playerState.value.muted ? 0 : playerState.value.volume,
          duration: videoDuration.value,
        })

        // Save progress every 10 seconds (check if we crossed a 10-second boundary)
        const currentInterval = Math.floor(realPosition / 10)
        const lastInterval = Math.floor(lastPosition.value / 10)
        if (currentInterval > lastInterval || (realPosition > 5 && lastPosition.value === 0)) {
          updateProgress(realPosition, videoDuration.value, { isPaused: !playerState.value.playing })
          lastPosition.value = realPosition
        }
      }
    } catch (error) {
      // Player not fully initialized yet, ignore
      logger.debug('Player not ready for timeupdate:', error.message)
    }
  }

  // Guards against advancing twice for one episode - an `ended` that fires again
  // (or a back-navigation that lands on the same page) must not replay the last
  // episode. Reset whenever the media item changes.
  let lastAdvance = { uuid: null, at: 0 }

  async function onVideoEnded() {
    // Block only an immediate repeat of the same episode (the player fires
    // `ended` again when a back-navigation lands on the same page). A real
    // rewatch minutes later may advance again.
    const now = Date.now()
    if (lastAdvance.uuid === uuid.value && now - lastAdvance.at < 5000) {
      logger.debug('[onVideoEnded] ignoring repeated ended for', uuid.value)
      return
    }
    lastAdvance = { uuid: uuid.value, at: now }

    // Use playerState if available
    const dur = playerState.value?.duration || duration.value || videoDuration.value
    if (dur > 0) {
      updateProgress(dur, dur, { eventName: 'stop' })
      if (contentType.value === 'episode') void onCompleted?.(uuid.value)
    }

    // Clear playback status on video end
    playbackStatus.clear()

    const completed = uuid.value
    if (navigationReady && !(await navigationReady())) return
    if (completed !== uuid.value) return
    const shouldAdvance =
      typeof shouldAutoAdvanceOnEnded === 'function'
        ? shouldAutoAdvanceOnEnded()
        : contentType.value === 'episode'
    if (shouldAdvance) {
      await playNextEpisode()
    } else onPlaybackFinished?.()
  }

  watch(
    () => [sessionId.value, playToken.value],
    () => {
      trickplayManifest.value = null
      setupTrickplaySprites()
    },
  )

  onUnmounted(() => {
    disposed = true
    cancelTrickplayPolling()
  })

  return {
    onPlayerMounted,
    onPlayerReady,
    onTimeUpdate,
    onVideoEnded,
    trickplayManifest,
  }
}
