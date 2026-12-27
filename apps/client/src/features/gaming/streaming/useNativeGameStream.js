import { resolveShortcuts } from 'src/features/gaming/controllers/gameShortcuts'
/**
 * The desktop shell renders GStreamer video in the main window. Forward
 * input and report native launch failures so users can diagnose missing
 * plugins or unsupported builds without silently switching to WebRTC in Vue.
 */

import {
  gameProfile,
  readPreferences,
  streamSize,
  videoRate,
  displaySize,
  matchGameDisplay,
} from 'src/features/gaming/sessions/gamePreferences'
import { ref, onScopeDispose } from 'vue'
import { useInterval } from 'src/shared/composables/useInterval'
import { desktopGame } from 'src/platform/desktop/game'
import { isDesktopApp } from 'src/platform/runtime'
import { logger } from 'src/shared/utils/logger'
import { useCouchMode } from 'src/shared/navigation/useCouchMode'

/**
 * Whether the desktop should use the native game path.
 *
 * A function rather than a constant so a test can flip it, and it mirrors
 * `usesNativePlayback` for media — the two have to agree, or a desktop user
 * would get mpv for films and a `<video>` for games.
 */
export function usesNativeGameStream() {
  if (typeof window === 'undefined') return false
  const forced = window.__STREAMARR_FORCE_NATIVE_GAME__
  if (forced !== undefined) return Boolean(forced)
  return isDesktopApp()
}

async function desktopNetwork() {
  const network = (await desktopGame.network().catch(() => null)) || navigator.connection?.type
  return ['wifi', 'ethernet', 'cellular'].includes(network) ? network : null
}

/**
 * Reduces a shell answer into the state the view renders.
 *
 * A plain function so the mapping is testable without a Tauri runtime — the same
 * shape as `reducePlayerEvent` for media.
 */
export function reduceGameOutcome(state, outcome, t) {
  const next = {
    ...state,
    running: false,
    runId: null,
    sessionId: null,
    error: null,
    errorStatus: null,
  }
  if (!outcome) {
    next.error = t('playPage.nativeGame.noResponse')
    return next
  }
  switch (outcome.kind) {
    case 'started':
      next.runId = outcome.runId
      next.sessionId = outcome.sessionId
      next.width = outcome.width
      next.height = outcome.height
      next.running = true
      next.controller = outcome.controller ?? null
      next.partyShared = outcome.partyShared ?? null
      break
    case 'refused':
      // Carried separately from the message: the UI has to recognise **409**
      // (the ROM is being fetched, so this is a wait rather than an error) and
      // matching on the text would break as soon as the wording changed.
      next.errorStatus = outcome.status ?? null
      // The shell's own message, not a paraphrase: it knows whether the server
      // refused, the transport failed or the profile is missing.
      next.error = outcome.advice ? `${outcome.problem} ${outcome.advice}` : outcome.problem
      break
    case 'notInBuild':
      next.error = t('playPage.nativeGame.unsupportedBuild')
      break
    default:
      next.error = t('playPage.nativeGame.unexpectedResponse', { kind: String(outcome.kind) })
  }
  return next
}

/** The state of one game stream, as the view needs it. */
export function emptyGameState() {
  return {
    running: false,
    runId: null,
    sessionId: null,
    width: 0,
    height: 0,
    /// The shell's word for the session state, e.g. `streaming`.
    phase: null,
    inputReady: false,
    error: null,
    /// The HTTP status behind a refusal, when there was one.
    errorStatus: null,
    /// The last reading from `game_stats`, or `null` before one arrived.
    stats: null,
  }
}

export function useNativeGameStream({ onEnded, selectedResolution, qualityScope, currentItem, t }) {
  const state = ref(emptyGameState())
  // The controllers are a single resource: while a game runs it owns them, and
  // the couch interface must stop polling or the two would split the event
  // stream between them.
  const couch = useCouchMode()
  const poller = useInterval(poll, 500)
  let disposed = false
  let revision = 0
  let checks = 0
  let pollingRun
  let statsRun

  async function start(
    itemGuid,
    platform = null,
    joinSession = null,
    mode = 'join',
    partyId = null,
    localPads = null,
  ) {
    if (disposed || state.value.running) return null
    const attempt = ++revision
    const current = () => attempt === revision && (!currentItem || currentItem() === itemGuid)
    if (!usesNativeGameStream()) {
      state.value = {
        ...emptyGameState(),
        error: t('playPage.nativeGame.desktopOnly'),
      }
      return null
    }
    const prefs = readPreferences(qualityScope?.(itemGuid))
    if (partyId) prefs.controllers = 1
    else if (localPads) prefs.controllers = localPads
    if (!joinSession && selectedResolution?.value) prefs.resolution = selectedResolution.value
    prefs.shortcuts = resolveShortcuts(prefs.shortcuts).byCode
    const profile = prefs.touchProfiles?.[itemGuid]
    if (profile?.active && profile.controls) {
      for (const field of [
        'relative',
        'mouseSpeed',
        'swapMouse',
        'reverseScroll',
        'deadzone',
        'swapFace',
      ]) {
        if (profile.controls[field] != null) prefs[field] = profile.controls[field]
      }
    }
    const transport = await desktopNetwork()
    if (!current()) return null
    const options = transport ? { ...prefs, ...gameProfile(prefs, transport) } : prefs
    const { width, height } = streamSize(options, displaySize())
    try {
      // The shell does the launch *and* the pipeline; this call returns as soon
      // as the thread is running, not when the first frame arrives.
      const outcome = await desktopGame.start({
        mediaGuid: itemGuid,
        ...(joinSession ? { joinSession, takeover: mode === 'takeover' } : {}),
        ...(partyId && !joinSession ? { partyId } : {}),
        width,
        height,
        platform,
        fps: options.fps,
        bitrateKbps: videoRate(options, { width, height }),
        options,
      })
      if (!current()) {
        // The view closed while the shell was starting. Detach just this
        // renderer, even if another window rejoined the same server session.
        if (outcome?.kind === 'started') await detach(outcome.runId)
        return null
      }
      if (outcome?.kind === 'preparingRunner') return { status: 'preparing_runner' }
      state.value = reduceGameOutcome({ ...emptyGameState(), network: transport }, outcome, t)
      if (state.value.running) {
        // Order matters: the couch poll is stopped *before* this one starts, so
        // no event is drained by the wrong reader in between.
        couch.setSuppressed(true)
        checks = 0
        poller.start()
      }
      return state.value
    } catch (error) {
      if (!current()) return null
      // A thrown error is the command itself failing — a different situation
      // from the shell answering `refused`, and it is worth showing as such.
      logger.error('Could not start game stream', error)
      state.value = {
        ...emptyGameState(),
        error: String(error?.message || error),
      }
      return null
    }
  }

  async function poll() {
    const run = state.value.runId
    if (run == null || pollingRun === run) return
    pollingRun = run
    try {
      const phase = await desktopGame.state()
      if (run !== state.value.runId) return
      if (phase === null || ['ended', 'stopped', 'failed', 'detached'].includes(phase)) {
        // Transport loss parks the game. Only explicit exits may release the server session.
        clearRun(phase)
        onEnded?.(phase)
        return
      }
      const network = ++checks % 10 === 0 ? await desktopNetwork() : state.value.network
      if (run !== state.value.runId) return
      state.value = { ...state.value, phase, network }
      if (checks % 2 === 0) void fetchStats(run)
    } catch (error) {
      logger.warn('Could not retrieve game state', error)
    } finally {
      if (pollingRun === run) pollingRun = undefined
    }
  }

  function clearRun(phase) {
    poller.stop()
    couch.setSuppressed(false)
    state.value = { ...state.value, running: false, phase, sessionId: null, runId: null }
  }

  /** Asks the server to rebuild its pipeline at the current window size. */
  async function matchResolution() {
    const run = state.value.runId
    if (run == null) return null
    const { width, height } = matchGameDisplay(displaySize(), {
      resolution: selectedResolution?.value ?? readPreferences().resolution,
    })
    const applied = await desktopGame.resize(width, height).catch(() => null)
    if (run !== state.value.runId) return null
    if (applied) {
      state.value = { ...state.value, width: applied[0], height: applied[1] }
    }
    return applied
  }

  /**
   * Live statistics for the running stream.
   *
   * `game_stats` answers `null` when nothing runs, and the panel shows a dash
   * rather than zeros — "not streaming" and "streaming at 0 fps" are different
   * answers.
   */
  async function fetchStats(run) {
    if (statsRun === run) return
    statsRun = run
    try {
      const stats = await desktopGame.stats()
      if (run === state.value.runId) state.value = { ...state.value, stats }
    } catch (error) {
      logger.debug('Could not retrieve game statistics', error)
    } finally {
      if (run === statsRun) statsRun = undefined
    }
  }

  async function detach(runId) {
    try {
      return await desktopGame.stop(runId)
    } catch (error) {
      logger.warn('Could not stop game stream', error)
      return false
    }
  }

  async function stop({ release = true } = {}) {
    ++revision
    const { runId, sessionId, controller } = state.value
    if (runId == null) return false
    clearRun('stopped')
    const stopped = await detach(runId)
    if (stopped && release && sessionId && controller == null) {
      try {
        const { stopGameSession } = await import('src/features/gaming/sessions/coordinatorService')
        await stopGameSession(sessionId)
      } catch (error) {
        logger.warn('Could not release game session', error)
      }
    }
    return stopped
  }

  onScopeDispose(() => {
    disposed = true
    void stop({ release: false })
  })

  return { state, start, stop, matchResolution }
}
