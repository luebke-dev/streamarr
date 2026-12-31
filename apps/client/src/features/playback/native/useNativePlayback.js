/**
 * Native playback, on whichever shell provides it.
 *
 * The video is decoded by a native player next to the webview, never by a `<video>`
 * element. What differs between shells is *who
 * resolves the stream*: the desktop shell asks the play endpoint itself, Android is handed
 * a URL the page already resolved. That difference is declared by the adapter as
 * `negotiation` and branched on here — the state machine, the progress reporting and the
 * track selection below are shared, so the two platforms cannot disagree about what
 * "playing", "watched" or "subtitles off" means.
 *
 * This composable does what the web player does — start playback, follow the position,
 * report progress — but the position comes from the shell's `player:state` events instead
 * of from a media element.
 *
 * # Why the position is reported through `useViewingProgress`
 *
 * Progress reporting is where the resume feature lives: the same endpoints, the same
 * payload, the same authentication. So the native path does not reimplement it — it calls
 * the *same* `updateProgress`, only with a position from a different source. Two
 * implementations of progress reporting would be two chances to disagree about what
 * "watched" means, and the server would have to reconcile them.
 *
 * # What it deliberately does not do
 *
 * It does not fall back to the web player when native playback fails. A silent fallback
 * would hide exactly the failures that matter — a missing mpv, a blocked port, a refused
 * decoder, a server that refuses — and it would mean shipping a `<video>` path the plan
 * excludes. The error is shown instead, and the message says what to do.
 */

import { ref, shallowRef, watch, onScopeDispose } from 'vue'
import { getNativePlayer, NATIVE_PLAYER_CONTRACT_VERSION } from 'src/platform/nativePlayer'
import { logger } from 'src/shared/utils/logger'

/**
 * Lets the native picture through while it plays.
 *
 * The shell renders into a Wayland subsurface *below* the webview, so the page is
 * transparent only while something is actually being drawn underneath. Toggled from the
 * playback state rather than from a page lifecycle, because the picture outlives a route change
 * and must not linger after it ends.
 *
 * A missing `document` is not an error: the composable is also used in tests.
 */
export function applyVideoBackdrop(isActive) {
  if (typeof document === 'undefined' || !document.body) {
    return
  }
  document.body.classList.toggle('streamarr-native-video', Boolean(isActive))
}

/**
 * The UI state of a native playback, derived from shell events.
 *
 * Kept as a plain reducer so the event handling is testable without a Tauri runtime or an
 * Android device.
 */
export function reducePlayerEvent(state, eventName, payload) {
  const next = { ...state }
  switch (eventName) {
    case 'player:started':
      next.active = true
      next.itemGuid = payload?.item_guid ?? state.itemGuid
      next.notices = payload?.notices ?? []
      next.isTranscode = Boolean(payload?.is_transcode)
      next.isResuming = Boolean(payload?.is_resuming)
      next.startPosition = payload?.start_position ?? 0
      next.error = null
      next.ended = false
      delete next.httpStatus
      delete next.errorCode
      break
    case 'player:loaded':
      next.loaded = true
      break
    case 'player:state':
      next.position = payload?.position ?? state.position
      next.duration = payload?.duration ?? state.duration
      next.bufferedSeconds = payload?.buffered_seconds ?? 0
      if (payload?.rate || payload?.speed) next.rate = payload.rate || payload.speed
      next.paused = Boolean(payload?.paused)
      next.dialogue = Boolean(payload?.dialogue)
      next.ended = Boolean(payload?.ended)
      next.loaded = Boolean(payload?.loaded) || state.loaded
      break
    case 'player:ended':
      // The player reports the position as the duration when a file ends; the shell
      // decides what to *store* for that (the end-margin rules), so nothing is inferred.
      next.ended = true
      next.paused = false
      break
    case 'player:stopped':
      next.active = false
      next.loaded = false
      break
    case 'player:error':
      // Android reports a decode or network failure as an event rather than a rejected
      // command, because the failure usually happens after `load()` already returned. It
      // still ends the playback: a player in an error state shows nothing.
      next.active = false
      next.loaded = false
      next.ended = false
      next.errorCode = payload?.code
      next.httpStatus = payload?.httpStatus
      next.position = payload?.position ?? state.position
      next.error = payload?.message ?? 'Wiedergabefehler'
      break
    default:
      break
  }
  return next
}

/** The state a playback starts from. */
export function initialPlayerState() {
  return {
    active: false,
    loaded: false,
    ended: false,
    paused: false,
    position: 0,
    duration: 0,
    bufferedSeconds: 0,
    itemGuid: null,
    notices: [],
    isTranscode: false,
    isResuming: false,
    startPosition: 0,
    error: null,
  }
}

/**
 * Whether native playback should be used for this content.
 *
 * Only video and audio. Books render in a reader and games stream through the Coordinator
 * path, so neither may be sent to a native video player — a book handed to mpv or to
 * Media3 would look like a mysterious failure to play anything.
 */
export function usesNativePlayback({ isDesktop = false, isAndroid = false, contentType } = {}) {
  if (!isDesktop && !isAndroid) return false
  return contentType === 'movie' || contentType === 'episode' || contentType === 'audio'
}

/**
 * Starts and follows a native playback.
 *
 * `onProgress(currentTime, duration)` is called with positions worth reporting; the caller
 * passes the existing progress reporter so both playback paths share one implementation.
 * Throttling lives in the player core, so this calls only when the position actually
 * changed enough to matter.
 */
export function useNativePlayback({
  releaseSession,
  onProgress,
  onSeek,
  onParty,
  onBack,
  onAction,
  gameOverlay = false,
} = {}) {
  const state = ref(initialPlayerState())
  // Driving the backdrop from the state rather than from the call sites keeps the one rule in
  // one place: the page is see-through exactly while the shell says a picture is playing.
  watch(
    () => state.value.active,
    (active, _, onCleanup) => {
      if (!active || gameOverlay || getNativePlayer()?.platform !== 'desktop') return
      applyVideoBackdrop(true)
      // The route may unmount before the asynchronous player stop event arrives.
      onCleanup(() => applyVideoBackdrop(false))
    },
    { immediate: true },
  )
  const summary = shallowRef(null)
  /** Unsubscribe returned by the adapter, or `null` while not subscribed. */
  let unsubscribe = null
  let lastReported = 0

  /** How far the position must move before another report is worth sending. */
  const REPORT_STEP_SECONDS = 10

  function apply({ name, payload }) {
    if (name === 'player:action') {
      if (state.value.active && payload?.itemGuid === state.value.itemGuid) onAction?.(payload)
      return
    }
    if (name === 'player:party' || name === 'player:back') {
      if (state.value.active && payload?.itemGuid === state.value.itemGuid) {
        if (name === 'player:party') onParty?.()
        else onBack?.()
      }
      return
    }
    if (name === 'player:seek') {
      if (
        state.value.active &&
        payload?.itemGuid === state.value.itemGuid &&
        Number.isFinite(payload.seconds) &&
        payload.seconds >= 0
      ) {
        if (typeof payload.paused === 'boolean') onSeek?.(payload.seconds, payload.paused)
        else onSeek?.(payload.seconds)
      }
      return
    }
    // The native thread can fail before the start acknowledgement reaches JS.
    // Only an explicit new start resets that error for the same item.
    if (
      name === 'player:started' &&
      state.value.error &&
      (!payload?.item_guid || state.value.itemGuid === payload.item_guid)
    )
      return
    const wasPaused = state.value.paused
    const wasLoaded = state.value.loaded
    state.value = reducePlayerEvent(state.value, name, payload)
    if (name === 'player:state' && typeof onProgress === 'function') {
      const { position, duration } = state.value
      // A pause, a seek backwards or a large step are all worth a report; a steady
      // playback is reported every ten seconds. The server's own rules then decide
      // whether the item counts as watched.
      const changed = wasPaused !== state.value.paused || (!wasLoaded && state.value.loaded)
      if (duration > 0 && (changed || Math.abs(position - lastReported) >= REPORT_STEP_SECONDS)) {
        lastReported = position
        try {
          onProgress(position, duration)
        } catch (error) {
          logger.warn('Fortschritt konnte nicht gemeldet werden:', error)
        }
      }
    }
  }

  /**
   * The adapter, or an error that says why there is none.
   *
   * Every entry point goes through this: on a plain web build the composable is not
   * supposed to be called at all (`usesNativePlayback` answers `false`), and a quiet
   * `undefined` here would turn a programming mistake into a playback that never starts.
   */
  function requirePlayer() {
    const player = getNativePlayer()
    if (!player) {
      throw new Error('Kein nativer Player verfügbar — die Weboberfläche spielt im Browser.')
    }
    if (player.contractVersion && player.contractVersion !== NATIVE_PLAYER_CONTRACT_VERSION) {
      logger.warn(
        `Player-Vertrag ${player.contractVersion} wird mit ` +
          `${NATIVE_PLAYER_CONTRACT_VERSION} angesprochen.`,
      )
    }
    return player
  }

  /** Subscribes to the shell's player events. */
  async function subscribe() {
    if (unsubscribe) return
    const player = getNativePlayer()
    if (!player) return
    unsubscribe = await player.subscribe(apply)
  }

  async function unsubscribeEvents() {
    const off = unsubscribe
    unsubscribe = null
    if (!off) return
    try {
      await off()
    } catch (error) {
      logger.warn('Ereignis konnte nicht abgemeldet werden:', error)
    }
  }

  /**
   * Starts playback of one library item — the shell-negotiated path (desktop).
   *
   * On a shell whose `negotiation` is `'ui'` this throws: the caller has to resolve the
   * stream first and call `open()`. See `negotiation` in `src/platform/nativePlayer.js`.
   */
  let qualityHeight = null
  let restarting = false
  let stopping = null
  async function acceptStart(result) {
    summary.value = result
    if (state.value.error) {
      const error = new Error(state.value.error)
      await stop()
      throw error
    }
    state.value = reducePlayerEvent(state.value, 'player:started', result)
    return result
  }

  async function start(
    itemGuid,
    startOverride = null,
    { height = null, offlineKey, localOnly = false } = {},
  ) {
    // A previous episode may still occupy the last server transcode slot.
    if (stopping) await stopping
    qualityHeight = height
    await subscribe()
    // A failed negotiation has no mpv time-pos yet. Keep the requested
    // timestamp through all retries instead of reporting a return to zero.
    state.value = {
      ...initialPlayerState(),
      active: true,
      itemGuid,
      position: startOverride ?? 0,
      startPosition: startOverride ?? 0,
    }
    summary.value = null
    lastReported = 0
    try {
      const result = offlineKey
        ? await requirePlayer().offline(itemGuid, offlineKey, startOverride)
        : await requirePlayer().start(itemGuid, startOverride, {
            gameOverlay,
            qualityHeight: height,
            localOnly,
          })
      if (result?.play_action) {
        state.value = { ...state.value, active: false }
        return result
      }
      return await acceptStart(result)
    } catch (error) {
      // The message comes from the shell and already says what to do about it (the
      // diagnosis is produced where the failure is known).
      state.value = { ...state.value, active: false, error: String(error?.message || error) }
      throw error
    }
  }

  /**
   * Plays a stream the page resolved itself — the UI-negotiated path (Android).
   *
   * `stream` is the plugin's own request shape (`PlaybackRequest.kt`): at minimum `url`
   * and `mimeType`, optionally `startPosition`, `title`, `artworkUrl`, `itemGuid`,
   * `subtitles` and `isLive`. Fields are passed through, not renamed, so there is one
   * description of the contract instead of two.
   */
  async function open(stream) {
    state.value = {
      ...initialPlayerState(),
      active: true,
      itemGuid: stream?.itemGuid ?? null,
      startPosition: stream?.startPosition ?? 0,
    }
    summary.value = null
    lastReported = 0
    try {
      const result = await requirePlayer().open(stream)
      return await acceptStart(result)
    } catch (error) {
      state.value = { ...state.value, active: false, error: String(error?.message || error) }
      throw error
    }
  }

  function stop() {
    if (stopping) return stopping
    const plan = summary.value
    stopping = (async () => {
      try {
        const report = await requirePlayer().stop()
        lastReported = 0
        return report
      } catch (error) {
        logger.warn('Wiedergabe konnte nicht beendet werden:', error)
        return null
      } finally {
        if (releaseSession && plan?.session_id && plan.play_token) {
          try {
            await releaseSession(plan.session_id, plan.play_token)
          } catch {
            logger.warn('Transcoding-Sitzung konnte nicht freigegeben werden')
          }
          if (summary.value === plan) summary.value = null
        }
      }
    })().finally(() => {
      stopping = null
    })
    return stopping
  }

  // The desktop window owns fullscreen, independently of document.fullscreenElement.
  const fullscreen = ref(false)
  async function toggleFullscreen() {
    const active = await requirePlayer().toggleFullscreen?.()
    if (typeof active === 'boolean') fullscreen.value = active
    return active
  }

  async function setPaused(paused) {
    await requirePlayer().setPaused(paused)
  }

  async function restartAt(target, height = qualityHeight) {
    if (restarting || !state.value.itemGuid) return
    restarting = true
    const { paused, itemGuid } = state.value
    try {
      if (releaseSession && summary.value?.session_id) await stop()
      // Reconnecting or seeking an existing stream is never an acquisition request.
      await start(itemGuid, target, { height, localOnly: true })
      if (paused) await setPaused(true)
    } finally {
      restarting = false
    }
  }

  async function seek(seconds, relative = false) {
    const plan = summary.value
    const target = Math.max(0, relative ? state.value.position + seconds : seconds)
    // A resumed HLS playlist contains no earlier segments. For long jumps
    // forward, avoid waiting for all intermediate segments to be encoded.
    if (
      plan?.is_transcode &&
      Number.isFinite(plan.stream_offset) &&
      (target < plan.stream_offset || target > state.value.position + 60)
    ) {
      // The game overlay owns the mix, geometry and episode state during a restart.
      if (gameOverlay && onSeek) return onSeek(target, state.value.paused)
      return restartAt(target)
    }
    await requirePlayer().seek(seconds, relative)
  }

  async function setTrackProperty(name, value) {
    await requirePlayer().setTrackProperty(name, value)
  }

  /**
   * The audio and subtitle tracks of the current file.
   *
   * Read from the native player, not from the browser's `TextTrack` API: a native client
   * has no browser text tracks, and the browser's list would describe the stream the
   * player was *given* rather than what it resolved after demuxing. For a container with
   * several audio tracks those differ.
   *
   * Returns `null` when nothing is playing — the caller shows "no track selection" rather
   * than an error, because "nothing is playing" is not a failure.
   */
  async function fetchTracks() {
    try {
      return await requirePlayer().fetchTracks()
    } catch (error) {
      // A missing track list must never stop playback; the player's own choice is a fine
      // fallback, and the user keeps watching.
      logger.warn('Spuren konnten nicht gelesen werden:', error)
      return null
    }
  }

  /**
   * Switches the audio track.
   *
   * Takes the player's own track id. Accepts `null` to hand the choice back to the player
   * — the same thing as "Automatic" in the interface. The adapter translates the wording
   * per shell (`aid` for mpv, a track-group selection for Media3).
   */
  async function selectAudioTrack(trackId) {
    await setTrackProperty('aid', trackId === null ? 'auto' : trackId)
  }

  /**
   * Switches the subtitle track, or turns subtitles off.
   *
   * `null` means "off". Passing `auto` instead would let the player pick a subtitle the
   * user just turned off, so the two cases are deliberately distinct here.
   */
  async function selectSubtitleTrack(trackId) {
    await setTrackProperty('sid', trackId === null ? 'no' : trackId)
  }

  onScopeDispose(() => {
    unsubscribeEvents()
  })

  return {
    state,
    summary,
    subscribe,
    unsubscribe: unsubscribeEvents,
    start,
    open,
    stop,
    setPaused,
    fullscreen,
    toggleFullscreen,
    seek,
    restartAt,
    setTrackProperty,
    fetchTracks,
    selectAudioTrack,
    selectSubtitleTrack,
  }
}
