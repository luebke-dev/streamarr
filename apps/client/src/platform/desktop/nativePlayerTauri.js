import { invoke as tauriInvoke } from '@tauri-apps/api/core'
import { listen as tauriListen } from '@tauri-apps/api/event'
import { isDesktopApp } from 'src/platform/runtime'
import { SHELL_EVENTS } from 'src/platform/playerEvents'
import { logger } from 'src/shared/utils/logger'

/** Native mpv playback via the desktop shell. The injected API is used in tests. */
export function createTauriAdapter(runtime = null) {
  if (!runtime && !isDesktopApp()) return null
  const invoke = runtime?.invoke ?? tauriInvoke
  const listen = runtime?.listen ?? tauriListen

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
    async start(
      itemGuid,
      startOverride = null,
      { gameOverlay, qualityHeight, localOnly, mediaSourceId, confirmedQuality, audioTrack } = {},
    ) {
      return invoke('play_media', {
        itemGuid,
        startOverride: startOverride ?? null,
        ...(qualityHeight ? { qualityHeight } : {}),
        ...(mediaSourceId ? { mediaSourceId } : {}),
        ...(confirmedQuality ? { confirmedQuality } : {}),
        ...(audioTrack != null && { audioTrack }),
        ...(gameOverlay ? { gameOverlay: true } : {}),
        ...(localOnly ? { localOnly: true } : {}),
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
