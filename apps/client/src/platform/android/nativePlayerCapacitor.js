/**
 * The Android adapter: a Capacitor plugin, Media3 behind it.
 *
 * The plugin (`apps/client/native/android/streamarr-player`) owns the decoder, the surface
 * and — from phase 2 on — the media session. It emits the same `player:*` event names the
 * desktop shell emits, so `useNativePlayback`'s reducer is shared rather than copied.
 *
 * # Why the plugin is reached through `window.Capacitor`
 *
 * The SPA does not depend on `@capacitor/core`; it asks `window.Capacitor` when it needs
 * to know whether it is native (`src/platform/authStorage.js`). Adding a package import here
 * would pull the Capacitor client into the web and desktop bundles to serve a platform
 * that is not in them. `Plugins` is a lazy proxy over the plugin headers, so a plugin that
 * is registered natively appears there without a JS proxy class.
 *
 * # Why the negotiation happens here and not in Kotlin
 *
 * The web layer already holds the device identity, the access token and the server URL,
 * and `/api/v1/play/{id}` answers in a shape the interface consumes anyway. Re-deriving it
 * in Kotlin would create a third copy of the same negotiation rules (the desktop's Rust is
 * the second) with no way to keep them honest. So Android is handed a resolved URL:
 * `negotiation: 'ui'`.
 */

import { watch } from 'vue'
import { getConfiguredServerUrl, getServerUrl } from 'src/platform/authStorage'
import { nativePlugin } from './plugin'
import { ANDROID_PLAYER_EVENTS } from 'src/platform/playerEvents'
import { logger } from 'src/shared/utils/logger'

/**
 * Translates the interface's track vocabulary into the plugin's.
 *
 * The desktop speaks mpv: `aid`/`sid`, `auto` for "let the player choose", `no` for "off".
 * Media3 has no such properties — it has track groups and a `TrackSelectionParameters` —
 * so the plugin takes a type and an id, and the two sentinels become explicit values
 * instead of magic strings. Keeping the interface's names here means the UI keeps writing
 * `aid`/`sid` for both shells (`selectAudioTrack`/`selectSubtitleTrack` in the composable)
 * and only this file knows there are two vocabularies.
 */
export function toAndroidTrackSelection(name, value) {
  if (name === 'aid' || name === 'vid') {
    return { type: name === 'aid' ? 'audio' : 'video', trackId: value === 'auto' ? null : value }
  }
  if (name === 'sid') {
    // `no` disables subtitles; `auto` would let Media3 pick one the user just turned off.
    return { type: 'subtitle', trackId: value === 'no' ? 'off' : value === 'auto' ? null : value }
  }
  return null
}

/**
 * Creates the Android adapter, or `null` outside a Capacitor shell with the plugin.
 *
 * @param {object} [runtime] Injected plugin for tests.
 */
export function createCapacitorAdapter(runtime = null) {
  const plugin = runtime ?? nativePlugin()
  if (!plugin) return null

  let stopRouting

  /** Calls a plugin method and turns a bridge rejection into an `Error`. */
  async function call(method, args) {
    try {
      return await plugin[method](args)
    } catch (error) {
      // The plugin's message already says what to do about the failure (a refused URL, a
      // missing decoder), so it is passed through instead of being rewrapped in a generic
      // sentence the user cannot act on.
      throw error instanceof Error ? error : new Error(String(error))
    }
  }

  return {
    platform: 'android',
    // The page negotiates and hands over a URL; see the note at the top of the file.
    negotiation: 'ui',

    isAvailable() {
      return true
    },

    /** What MediaCodec can decode on this device — measured, not assumed. */
    async capabilities() {
      return call('capabilities')
    },

    /**
     * Not used on Android: nothing negotiates on this side, so an `itemGuid` alone would
     * leave the plugin with no stream to open.
     */
    async start() {
      throw new Error('Auf Android verhandelt die Oberfläche die Wiedergabe; nutze open(stream).')
    },

    /**
     * Plays a stream the page already resolved.
     *
     * The request is the plugin's own contract, passed through untouched: the shape is
     * documented once, in `PlaybackRequest.kt`, and an adapter that renamed its fields
     * would need a second translation to keep in sync.
     */
    async open(stream) {
      stopRouting?.()
      stopRouting = undefined
      const library = getConfiguredServerUrl()
      const base = () => getServerUrl().replace(/\/+$/, '')
      const source = base()
      const pending = call('load', stream)
      if (source.startsWith('https://') && stream.url?.startsWith(source + '/api/stream/')) {
        // Keep Media3's buffer and decoder alive. The same route selection serves
        // game PiP and regular playback, including changes while load is pending.
        const unwatch = watch(base, (target) => {
          if (getConfiguredServerUrl() !== library) return
          call('setStreamRoute', { source, target }).catch(() =>
            logger.warn('Android-Videoroute konnte nicht gewechselt werden'),
          )
        })
        stopRouting = unwatch
        return pending.catch((error) => {
          unwatch()
          throw error
        })
      }
      return pending
    },

    async stop() {
      stopRouting?.()
      stopRouting = undefined
      return call('stop')
    },

    async setPaused(paused) {
      await call('setPaused', { paused })
    },

    playbackExtras(options) {
      return call('playbackExtras', options)
    },

    async toggleFullscreen() {
      return (await call('toggleFullscreen'))?.fullscreen
    },

    async enterPictureInPicture() {
      return (await call('enterVideoPip')).active
    },

    async metrics() {
      const { mediaVolume, ...metrics } = await call('videoMetrics')
      if (mediaVolume) metrics.volume = (mediaVolume.step * 100) / mediaVolume.max
      return metrics
    },

    listenVolume(onChange) {
      return plugin.addListener('media:volume', ({ step, max }) => onChange(step / max))
    },

    async seek(seconds, relative = false) {
      await call('seek', { seconds, relative })
    },

    async setTrackProperty(name, value) {
      if (name === 'volume') return call('mediaVolume', { percent: value })
      if (['panscan', 'brightness', 'speed', 'mute'].includes(name)) {
        return call('videoProperty', { name, value })
      }
      const selection = toAndroidTrackSelection(name, value)
      if (!selection) {
        // Unknown property: the desktop would pass it to mpv, which may or may not know
        // it. Here there is no such escape hatch, and inventing one would hide a typo.
        throw new Error(`Unbekannte Spur-Eigenschaft auf Android: ${name}`)
      }
      await call('setTrack', selection)
    },

    /** Audio and subtitle tracks as Media3 resolved them after demuxing. */
    async fetchTracks() {
      return call('tracks')
    },

    async subscribe(handler) {
      const handles = []
      for (const name of ANDROID_PLAYER_EVENTS) {
        const handle = await plugin.addListener(name, (payload) => handler({ name, payload }))
        handles.push(handle)
      }
      return async () => {
        for (const handle of handles) {
          try {
            await handle.remove()
          } catch (error) {
            logger.warn('Ereignis konnte nicht abgemeldet werden:', error)
          }
        }
      }
    },
  }
}
