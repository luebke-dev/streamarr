/**
 * The desktop adapter: Tauri commands, mpv behind them.
 *
 * This is the code that used to live inside `useNativePlayback`. It moved here unchanged
 * in behaviour — same command names, same payloads, same event names — because those are
 * a contract with `apps/client/src-tauri/src/commands/player.rs`, and the desktop tests
 * assert exactly them. The move is what lets Android reuse the composable.
 *
 * Imports of `@tauri-apps/api` stay dynamic: a Capacitor or plain-web bundle must not
 * pull the Tauri client in, and a failed import is a normal state on those platforms
 * rather than an error to report.
 */

import { logger } from 'src/utils/logger'

/**
 * The events the shell emits — see `apps/client/src-tauri/src/commands/player.rs`.
 *
 * Errors after load are distinct from an intentional stop.
 */
const SHELL_EVENTS = [
  'player:started',
  'player:loaded',
  'player:state',
  'player:ended',
  'player:stopped',
  'player:error',
]

/** Loads the Tauri core API, or `null` when this is not a Tauri window. */
async function tauriCore() {
  try {
    return await import('@tauri-apps/api/core')
  } catch (error) {
    logger.debug('Tauri-API nicht verfügbar:', error)
    return null
  }
}

/**
 * Whether this is a Tauri window.
 *
 * `window.__TAURI_INTERNALS__` is what `@tauri-apps/api`'s own `isTauri()` checks, so this
 * agrees with `desktopPlatform.isDesktopApp()` without importing it — an import that would
 * pull the Tauri client into every bundle just to answer a boolean.
 */
function hasTauriRuntime() {
  return typeof window !== 'undefined' && Boolean(window.__TAURI_INTERNALS__)
}

/**
 * Creates the desktop adapter, or `null` outside a Tauri window.
 *
 * @param {object} [runtime] Injected API for tests: `{ invoke, listen }`.
 */
export function createTauriAdapter(runtime = null) {
  const available = runtime ? true : hasTauriRuntime()
  if (!available) return null

  /** Resolves `invoke`, from the injected runtime or the real client. */
  async function invoke(command, args) {
    // Commands without arguments are called with one argument only. Passing `undefined`
    // explicitly changes what the shell receives (`null` instead of no payload), and the
    // desktop tests assert the call shape.
    const call = (fn) => (args === undefined ? fn(command) : fn(command, args))
    if (runtime?.invoke) return call(runtime.invoke)
    const core = await tauriCore()
    if (!core) throw new Error('Die Tauri-API ist nicht erreichbar.')
    return call(core.invoke)
  }

  /** Resolves `listen`, from the injected runtime or the real client. */
  async function listen(eventName, handler) {
    if (runtime?.listen) return runtime.listen(eventName, handler)
    const { listen: realListen } = await import('@tauri-apps/api/event')
    return realListen(eventName, handler)
  }

  return {
    platform: 'desktop',
    // The shell asks the play endpoint and starts mpv; the page never builds a URL.
    negotiation: 'shell',

    isAvailable() {
      return true
    },

    /** What mpv can decode, measured by the shell (task 2.2/2.9). */
    async capabilities() {
      return invoke('capabilities')
    },

    preload: (itemGuid) => invoke('play_media',{itemGuid,preload:true,startOverride:0}),
    cancelPreload: (itemGuid) => invoke('cancel_preload',{itemGuid}),
    offline: (itemGuid,offlineKey,startOverride) => invoke('play_media',{itemGuid,offlineKey,startOverride}),
    /** Starts one library item. The shell resolves the stream itself. */
    async start(itemGuid, startOverride = null, gameOverlay = false, qualityHeight = null) {
      return invoke('play_media', {
        itemGuid,
        startOverride: startOverride ?? null,
        ...(qualityHeight ? { qualityHeight } : {}),
        ...(gameOverlay ? { gameOverlay: true } : {}),
      })
    },

    /**
     * Not used on the desktop: the shell negotiates, so there is no URL for the page to
     * hand over. Throwing is deliberate — a silent no-op would look like a playback that
     * simply never started.
     */
    async open() {
      throw new Error('Auf dem Desktop verhandelt die Shell die Wiedergabe; nutze start(itemGuid).')
    },

    async stop() {
      return invoke('player_stop')
    },

    toggleFullscreen() {
      return invoke('player_toggle_fullscreen')
    },

    async setPaused(paused) {
      await invoke('player_set_paused', { paused })
    },

    async seek(seconds, relative = false) {
      await invoke('player_seek', { seconds, relative })
    },

    async setTrackProperty(name, value) {
      await invoke('player_set_property', { name, value })
    },

    /** Audio and subtitle tracks from mpv, not from a `<video>` element. */
    metrics: () => invoke('player_metrics'),

    async fetchTracks() {
      return invoke('player_tracks')
    },

    /**
     * Subscribes to the shell's events.
     *
     * Resolves to the unsubscribe function. The caller owns it: a component that unmounts
     * during a playback would otherwise keep receiving states after its refs are gone.
     */
    async subscribe(handler) {
      const offs = []
      for (const name of SHELL_EVENTS) {
        const off = await listen(name, (event) => handler({ name, payload: event.payload }))
        offs.push(off)
      }
      return async () => {
        for (const off of offs) {
          try {
            await off()
          } catch (error) {
            logger.warn('Ereignis konnte nicht abgemeldet werden:', error)
          }
        }
      }
    },
  }
}
