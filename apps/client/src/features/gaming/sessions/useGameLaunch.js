import { waitForRunner } from './waitForRunner'
import { desktopGame } from 'src/platform/desktop/game'
import { Notify } from 'quasar'
import { androidGameNetwork } from 'src/platform/android/game'
import { isUsingLink } from 'src/shared/api/linkRouting'
import { probeRelay } from 'src/features/gaming/streaming/gameDiagnostics'
import {
  gameViewport,
  gameProfile,
  gameStartRate,
  gameSourceFps,
  hasTouchGameControls,
  readPreferences,
  gameQualityKey,
  streamSize,
  webVideoRate,
} from 'src/features/gaming/sessions/gamePreferences'
import { onScopeDispose, ref } from 'vue'
import { isAndroidApp, isDesktopApp } from 'src/platform/runtime'
import {
  attachGameSession,
  launchGameSession,
  getGamePlatforms,
  gamePreflight,
} from 'src/features/gaming/sessions/coordinatorService'
import { logger } from 'src/shared/utils/logger'
import {
  useNativeGameStream,
  usesNativeGameStream,
} from 'src/features/gaming/streaming/useNativeGameStream'

function isDnsFailure(error) {
  return (
    isAndroidApp() &&
    !error?.response &&
    [error, error?.cause].some(
      (e) => e?.code === 'UnknownHostException' || /^Unable to resolve host "/.test(e?.message),
    )
  )
}

export function useGameLaunch({
  onDetached,
  userId = () => null,
  attachment = () => null,
  party,
  uuid,
  status,
  loading,
  errorMessage,
  t,
}) {
  const preparingRunner = ref(false)
  const setPreparing = (value) => {
    preparingRunner.value = value
  }
  const gameSize = ref(null)
  const gameSessionId = ref('')
  const wsTicket = ref('')
  const websocketUrl = ref('')
  const gameIceServers = ref([])
  // Platforms the game can be played on (N64, PC, …) for the version picker.
  const gamePlatforms = ref([])
  const selectedPlatform = ref(null)
  const selectedResolution = ref()

  // The desktop plays games through the shell, not through a `<video>` element:
  // the plan's architecture rule is that every video output is native, and the
  // webview is UI chrome. The two paths share the platform picker and
  // the status handling; only the player differs.
  const qualityScope = (id) => gameQualityKey(userId(), id)
  const native = useNativeGameStream({
    t,
    qualityScope,
    currentItem: () => uuid.value,
    selectedResolution,
    onEnded: (phase) => {
      // The shell's session ended, so this is not an error. `goBack` is the
      // caller's, through the same `disconnected` route the web path uses.
      status.value = phase === 'failed' ? 'error' : 'idle'
      if (phase === 'detached') onDetached?.()
      if (phase === 'failed') {
        errorMessage.value = t('playPage.failedToStartGame')
      }
    },
  })

  async function fetchGamePlatforms() {
    if (attachment()) return []
    selectedResolution.value = readPreferences(qualityScope(uuid.value)).resolution
    try {
      const platforms = await getGamePlatforms(uuid.value)
      const options = platforms.filter((p) => p.downloaded || p.release_available)
      const preferred = options.find((p) => p.downloaded && p.roms?.some((r) => r.selected))
      gamePlatforms.value = preferred ? [preferred] : options
    } catch (error) {
      logger.warn('Failed to load game platforms', error)
      gamePlatforms.value = []
      return null
    }
    return gamePlatforms.value
  }

  let launchId = 0
  onScopeDispose(() => launchId++)

  function launchFailure(code, detail) {
    if (code === 409 && attachment()) return t('party.gameFull')
    if ([403, 404].includes(code) && attachment()?.party) return t('party.unavailable')
    if (code === 423) return t('playPage.gameProfileBusy')
    return detail || t('playPage.failedToStartGame')
  }

  async function launchGameStream(platform = null) {
    const id = ++launchId
    const game = uuid.value
    preparingRunner.value = false
    const stale = () => id !== launchId || uuid.value !== game
    selectedPlatform.value = platform
    const target = attachment()
    let partyId = null
    if (party) {
      loading.value = true
      try {
        partyId = await party.prepare(target)
      } catch {
        if (stale()) return
        status.value = 'error'
        errorMessage.value = t(target ? 'party.unavailable' : 'party.noLaunch')
        loading.value = false
        return
      }
      if (stale()) return
    }
    if (usesNativeGameStream() && (!target || ['join', 'takeover'].includes(target.mode))) {
      return launchNativeGameStream(platform, target, partyId, stale)
    }
    try {
      loading.value = true
      const dpr = window.devicePixelRatio || 1
      const header = document.querySelector('.q-header')
      const headerH = header ? header.offsetHeight : 0
      const fullscreen = isAndroidApp() && window.screen?.width && window.screen?.height
      const [viewportWidth, viewportHeight] = gameViewport(
        fullscreen ? window.screen.width : window.innerWidth,
        fullscreen ? window.screen.height : window.innerHeight,
        headerH,
        fullscreen || hasTouchGameControls(),
      )
      // WebView rounds CSS screen sizes. Round physical pixels once, to the nearest even pair.
      const evenWidth = 2 * Math.round((viewportWidth * dpr) / 2)
      const evenHeight = 2 * Math.round((viewportHeight * dpr) / 2)
      const width = Math.max(64, Math.min(7680, evenWidth))
      const height = Math.max(64, Math.min(4320, evenHeight))

      const saved = readPreferences(qualityScope(game))
      if (!target && selectedResolution.value) saved.resolution = selectedResolution.value
      const prefs = isAndroidApp()
        ? {
            ...saved,
            ...gameProfile(saved, navigator.connection?.type === 'cellular' ? 'cellular' : 'wifi'),
          }
        : saved
      const size = streamSize(prefs, { width, height })
      const remote = isUsingLink()
      if (remote) {
        const online = await gamePreflight(game)
          .then((servers) => probeRelay(servers))
          .catch((error) => {
            if ([401, 403].includes(error.response?.status)) throw error
            return false
          })
        if (stale() || document.hidden) return
        // TURN is a fallback. A direct connection can still work.
        if (!online) Notify.create({ type: 'warning', message: t('playPage.relayProbeFailed') })
      }
      const rate = webVideoRate(prefs, size)
      const info = isAndroidApp() && !target ? await androidGameNetwork() : {}
      if (stale() || document.hidden) return
      const start = gameStartRate(
        { ...info, network: info.network ?? navigator.connection?.type },
        remote,
      )
      const launch = () =>
        launchGameSession(game, {
          ...size,
          platform,
          ...(partyId ? { partyId } : {}),
          ...(party?.localPads?.value ? { controllers: party.localPads.value } : {}),
          fps: isAndroidApp() ? gameSourceFps(saved) : prefs.fps,
          bitrateKbps: start && prefs.adaptive !== false ? Math.min(start * 1000, rate) : rate,
        })
      // Only a failed name lookup proves the launch POST never reached the host.
      const data = target
        ? await attachGameSession(game, { ...target, ...size })
        : await waitForRunner(launch, stale, setPreparing).catch(async (error) => {
            if (!isDnsFailure(error) || document.hidden) throw error
            await new Promise((resolve) => setTimeout(resolve, 2000))
            if (stale() || document.hidden) throw error
            return waitForRunner(launch, stale, setPreparing)
          })

      if (stale()) return
      party?.started(data, partyId)
      gameSize.value = size
      gameSessionId.value = data.session_id
      wsTicket.value = data.ws_ticket || ''
      websocketUrl.value = data.websocket_url || ''
      gameIceServers.value = data.ice_servers || []
      status.value = 'game-streaming'
      loading.value = false
    } catch (error) {
      if (stale()) return
      // 409 = the ROM for the chosen platform isn't downloaded yet; the backend
      // has kicked off the acquisition. Reuse the SAME download-waiting screen
      // as movies/episodes — the caller starts the shared download polling,
      // which relaunches the game (onAvailable) once the ROM is on disk.
      if (!target && error.response?.status === 409) {
        status.value = 'downloading'
        errorMessage.value = ''
        loading.value = false
        return
      }
      logger.error('Failed to start game streaming session', error)
      status.value = 'error'
      errorMessage.value =
        error.code === 'RUNNER_TIMEOUT'
          ? t('playPage.runnerTimeout')
          : isDnsFailure(error)
            ? t('playPage.gameHostUnresolved')
            : launchFailure(error.response?.status, error.response?.data?.detail)
      loading.value = false
    }
  }

  /**
   * Starts the game stream in the shell.
   *
   * Returns the same way the web path does — a session object, or `null` after
   * setting `status`/`errorMessage` — so the caller needs no branch. The
   * difference is where the picture comes from, and that is the whole point.
   */
  async function launchNativeGameStream(platform, target, partyId, stale) {
    loading.value = true
    const start = () =>
      native.start(
        uuid.value,
        platform,
        target?.session_id,
        target?.mode,
        ...(party?.localPads?.value ? [null, party.localPads.value] : partyId ? [partyId] : []),
      )
    let result
    try {
      result = await waitForRunner(start, stale, setPreparing)
    } catch (error) {
      if (stale()) return null
      status.value = 'error'
      errorMessage.value =
        error.code === 'RUNNER_TIMEOUT' ? t('playPage.runnerTimeout') : error.message
      loading.value = false
      return null
    }
    if (stale()) return null
    loading.value = false
    if (result?.running) {
      party?.started(result, partyId)
      status.value = 'native-game-streaming'
      return result
    }

    // 409 is not a failure: the server has started fetching the ROM and the
    // caller's download polling relaunches the game when it lands. The shell
    // carries the *status code* for exactly this reason — matching on the
    // message text would break the moment the wording changed.
    const outcomeStatus = result?.errorStatus
    if (!target && outcomeStatus === 409) {
      status.value = 'downloading'
      errorMessage.value = ''
      return null
    }
    status.value = 'error'
    errorMessage.value = launchFailure(outcomeStatus, result?.error)
    return null
  }

  /** Asks the server to rebuild its pipeline at the current window size. */
  async function matchResolution() {
    return native.matchResolution()
  }

  /** Ends the native stream and tells the server. */
  async function stopNativeGameStream(options) {
    ++launchId
    return native.stop(options)
  }

  async function toggleGameFullscreen() {
    if (!isDesktopApp()) return
    await desktopGame.fullscreen().catch(() => {})
  }

  return {
    preparingRunner,
    gameSessionId,
    gameSize,
    wsTicket,
    websocketUrl,
    gameIceServers,
    gamePlatforms,
    selectedPlatform,
    selectedResolution,
    fetchGamePlatforms,
    launchGameStream,
    // The native path's state and controls, so the view can render the same
    // toolbar whether the picture comes from a `<video>` or from the shell.
    nativeGame: native.state,
    matchResolution,
    stopNativeGameStream,
    toggleGameFullscreen,
  }
}
