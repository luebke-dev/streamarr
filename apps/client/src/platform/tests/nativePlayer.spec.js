/**
 * The shell-independent player boundary.
 *
 * Two shells now sit behind one contract, and the interesting failures are all about the
 * seam rather than the video: an adapter that is picked when it should not be, an event
 * name one side spells differently, a track property translated into the wrong vocabulary.
 * Those are cheap to catch here and expensive to catch on a phone.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

vi.mock('src/shared/utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

import { ANDROID_PLAYER_EVENTS as PLAYER_EVENTS } from 'src/platform/playerEvents'
import { linkRoute, setServerUrl, SERVER_URL_KEY } from 'src/platform/authStorage'
import { effectScope, nextTick } from 'vue'
import {
  getNativePlayer,
  isNativePlaybackAvailable,
  resetNativePlayer,
  NATIVE_PLAYER_CONTRACT_VERSION,
} from 'src/platform/nativePlayer'
import {
  createCapacitorAdapter,
  toAndroidTrackSelection,
} from 'src/platform/android/nativePlayerCapacitor'
import {
  useNativePlayback,
  usesNativePlayback,
} from 'src/features/playback/native/useNativePlayback'

/** A plugin stub shaped like the real bridge: methods plus `addListener`. */
function fakePlugin(overrides = {}) {
  const listeners = []
  return {
    load: vi.fn().mockResolvedValue({ item_guid: 'abc', start_position: 12 }),
    stop: vi.fn().mockResolvedValue({ position: 30 }),
    setPaused: vi.fn().mockResolvedValue(undefined),
    seek: vi.fn().mockResolvedValue(undefined),
    setTrack: vi.fn().mockResolvedValue(undefined),
    tracks: vi.fn().mockResolvedValue({ audio: [], subtitles: [] }),
    capabilities: vi.fn().mockResolvedValue({ video_codecs: ['h264'] }),
    addListener: vi.fn(async (name, handler) => {
      listeners.push({ name, handler })
      return { remove: vi.fn().mockResolvedValue(undefined) }
    }),
    /** Emits an event the way `notifyListeners` does. */
    emit(name, payload) {
      for (const entry of listeners.filter((item) => item.name === name)) entry.handler(payload)
    },
    listeners,
    ...overrides,
  }
}

beforeEach(() => {
  resetNativePlayer()
  delete window.__TAURI_INTERNALS__
  delete window.Capacitor
})

afterEach(() => {
  resetNativePlayer()
  delete window.__TAURI_INTERNALS__
  delete window.Capacitor
})

describe('adapter selection', () => {
  it('has no native player on the web build', () => {
    // Not an error state: the web player is the reference implementation, and the
    // interface is required to keep working without an adapter.
    expect(getNativePlayer()).toBeNull()
    expect(isNativePlaybackAvailable()).toBe(false)
  })

  it('picks the desktop adapter in a Tauri window', () => {
    window.__TAURI_INTERNALS__ = { invoke: vi.fn() }

    const player = getNativePlayer()

    expect(player.platform).toBe('desktop')
    // The desktop shell negotiates the stream itself; the page only names the item.
    expect(player.negotiation).toBe('shell')
    expect(player.contractVersion).toBe(NATIVE_PLAYER_CONTRACT_VERSION)
  })

  it('picks the Android adapter when the Capacitor plugin is registered', () => {
    window.Capacitor = { Plugins: { StreamarrPlayer: fakePlugin() } }

    const player = getNativePlayer()

    expect(player.platform).toBe('android')
    // The page negotiates and hands over a URL; Kotlin does not ask the play endpoint.
    expect(player.negotiation).toBe('ui')
  })

  it('ignores a Capacitor shell without the player plugin', () => {
    // A plain Capacitor build (no native plugin installed) must not be mistaken for a
    // native player: every call would then fail on a missing method instead of falling
    // back to the web path.
    window.Capacitor = { Plugins: {} }
    expect(getNativePlayer()).toBeNull()
  })

  it('resolves the adapter once, not per call', () => {
    // Detection is a runtime property; a per-call probe could answer "not there" while the
    // bridge is half-loaded and send a single playback down the wrong path.
    window.Capacitor = { Plugins: { StreamarrPlayer: fakePlugin() } }

    expect(getNativePlayer()).toBe(getNativePlayer())
  })
})

describe('Android track vocabulary', () => {
  it('translates "automatic" and "off" instead of passing mpv words through', () => {
    expect(toAndroidTrackSelection('aid', 'auto')).toEqual({ type: 'audio', trackId: null })
    // "off" has to stay distinct from "automatic": a user who turned subtitles off must
    // not get the player's own choice back at the next scene.
    expect(toAndroidTrackSelection('sid', 'no')).toEqual({ type: 'subtitle', trackId: 'off' })
    expect(toAndroidTrackSelection('sid', 'auto')).toEqual({ type: 'subtitle', trackId: null })
    expect(toAndroidTrackSelection('sid', 3)).toEqual({ type: 'subtitle', trackId: 3 })
  })

  it('refuses a property it does not know', () => {
    expect(toAndroidTrackSelection('volume', 80)).toBeNull()
  })
})

describe('capacitor adapter', () => {
  it('passes the resolved stream to the plugin untouched', async () => {
    const plugin = fakePlugin()
    const adapter = createCapacitorAdapter(plugin)
    const stream = {
      url: 'https://srv/api/stream/file?token=t',
      mimeType: 'video/mp4',
      startPosition: 90,
      itemGuid: 'abc',
    }

    await adapter.open(stream)

    // No renaming here: `PlaybackRequest.kt` is the one description of this shape, and a
    // second translation would need keeping in sync.
    expect(plugin.load).toHaveBeenCalledWith(stream)
  })

  it.each([true, false])(
    'keeps buffered video across route changes (overlay %s)',
    async (gameOverlay) => {
      const local = 'https://home.test'
      const remote = 'https://remote.test'
      const plugin = fakePlugin({ setStreamRoute: vi.fn() })
      const adapter = createCapacitorAdapter(plugin)
      setServerUrl(local)
      try {
        await adapter.open({ url: local + '/api/stream/live/playlist.m3u8', gameOverlay })
        linkRoute.value = { local, remote }
        await nextTick()
        expect(plugin.setStreamRoute).toHaveBeenCalledWith({ source: local, target: remote })
        linkRoute.value = null
        await nextTick()
        expect(plugin.setStreamRoute).toHaveBeenLastCalledWith({ source: local, target: local })
        expect(plugin.load).toHaveBeenCalledOnce()
        expect(plugin.stop).not.toHaveBeenCalled()
        await adapter.stop()
        linkRoute.value = { local, remote }
        await nextTick()
        expect(plugin.setStreamRoute).toHaveBeenCalledTimes(2)
      } finally {
        linkRoute.value = null
        localStorage.removeItem(SERVER_URL_KEY)
      }
    },
  )

  it('reports the same event names the desktop emits', async () => {
    const plugin = fakePlugin()
    const adapter = createCapacitorAdapter(plugin)
    const seen = []
    const off = await adapter.subscribe((event) => seen.push(event))

    plugin.emit('player:state', { position: 4, duration: 100 })

    expect(seen).toEqual([{ name: 'player:state', payload: { position: 4, duration: 100 } }])
    // Subscribed to every event in the shared list, so the reducer needs no platform
    // knowledge.
    expect(plugin.listeners.map((entry) => entry.name).sort()).toEqual([...PLAYER_EVENTS].sort())

    await off()
  })

  it('subscribes to the events the plugin really emits', async () => {
    // A typo here would be invisible: Capacitor accepts any event name, and the interface
    // would simply never learn that playback started.
    const plugin = fakePlugin()
    const adapter = createCapacitorAdapter(plugin)
    await adapter.subscribe(() => {})

    expect(plugin.addListener.mock.calls.map(([name]) => name)).toEqual(PLAYER_EVENTS)
  })
})

describe('useNativePlayback on the UI-negotiated path', () => {
  const stream = { url: 'https://srv/s.m3u8', mimeType: 'application/x-mpegURL', itemGuid: 'abc' }

  /** Runs the composable inside a scope so its lifecycle hooks have an owner. */
  function withPlayback(options = {}) {
    const scope = effectScope()
    const playback = scope.run(() => useNativePlayback(options))
    return { playback, scope }
  }

  it('puts UI-negotiated playback under the shared controls and reports live state', async () => {
    const plugin = fakePlugin({
      load: vi.fn().mockResolvedValue({ item_guid: 'abc', fullscreen: true }),
      toggleFullscreen: vi.fn().mockResolvedValue({ fullscreen: false }),
    })
    window.Capacitor = { Plugins: { StreamarrPlayer: plugin } }
    const { playback, scope } = withPlayback()
    try {
      await playback.subscribe()
      await playback.open(stream)
      await nextTick()
      expect(document.body.classList.contains('streamarr-native-video')).toBe(true)
      expect(playback.fullscreen.value).toBe(true)
      await playback.toggleFullscreen()
      expect(playback.fullscreen.value).toBe(false)
      plugin.emit('player:state', {
        position: 11,
        buffered_seconds: 18,
        tracks_revision: 3,
        paused: true,
      })
      expect(playback.state.value).toMatchObject({
        position: 11,
        bufferedSeconds: 18,
        tracksRevision: 3,
        paused: true,
      })
    } finally {
      scope.stop()
    }
    expect(document.body.classList.contains('streamarr-native-video')).toBe(false)
  })

  it('leaves game overlays in control of their own WebView backdrop', async () => {
    window.Capacitor = { Plugins: { StreamarrPlayer: fakePlugin() } }
    const { playback, scope } = withPlayback({ gameOverlay: true })
    await playback.open(stream)
    await nextTick()
    expect(document.body.classList.contains('streamarr-native-video')).toBe(false)
    scope.stop()
  })

  it('routes shared decoder, audio and display controls to Media3', async () => {
    const plugin = fakePlugin({
      enterVideoPip: vi.fn().mockResolvedValue({ active: true }),
      videoProperty: vi.fn(),
      mediaVolume: vi.fn(),
      videoMetrics: vi.fn().mockResolvedValue({ mediaVolume: { step: 9, max: 15 }, width: 1920 }),
    })
    const player = createCapacitorAdapter(plugin)
    expect(await player.metrics()).toMatchObject({ width: 1920, volume: 60 })
    expect(await player.enterPictureInPicture()).toBe(true)
    expect(plugin.enterVideoPip).toHaveBeenCalledOnce()
    for (const [name, value] of [
      ['speed', 1.25],
      ['brightness', -26],
      ['panscan', 1],
      ['mute', true],
    ]) {
      await player.setTrackProperty(name, value)
      expect(plugin.videoProperty).toHaveBeenLastCalledWith({ name, value })
    }
    await player.setTrackProperty('volume', 55)
    expect(plugin.mediaVolume).toHaveBeenCalledWith({ percent: 55 })
    const update = vi.fn()
    await player.listenVolume(update)
    plugin.emit('media:volume', { step: 5, max: 20 })
    expect(update).toHaveBeenCalledWith(0.25)
    for (const [value, trackId] of [
      [0, 0],
      ['auto', null],
    ]) {
      await player.setTrackProperty('vid', value)
      expect(plugin.setTrack).toHaveBeenLastCalledWith({ type: 'video', trackId })
    }
  })

  it('routes server seeks only for the current Android playback', async () => {
    const plugin = fakePlugin()
    window.Capacitor = { Plugins: { StreamarrPlayer: plugin } }
    const onSeek = vi.fn()
    const { playback, scope } = withPlayback({ onSeek })
    await playback.subscribe()
    await playback.open(stream)
    plugin.emit('player:seek', { itemGuid: 'previous', seconds: 200 })
    plugin.emit('player:seek', { itemGuid: 'abc', seconds: -1 })
    plugin.emit('player:seek', { itemGuid: 'abc', seconds: 1800 })
    plugin.emit('player:stopped', {})
    plugin.emit('player:seek', { itemGuid: 'abc', seconds: 99 })
    expect(onSeek).toHaveBeenCalledExactlyOnceWith(1800)
    scope.stop()
  })

  it('reduces the plugin summary into the started state', async () => {
    const plugin = fakePlugin({
      load: vi.fn().mockResolvedValue({
        item_guid: 'abc',
        start_position: 12,
        is_resuming: true,
        notices: [{ kind: 'resuming' }],
      }),
    })
    window.Capacitor = { Plugins: { StreamarrPlayer: plugin } }

    const { playback, scope } = withPlayback()
    const summary = await playback.open(stream)

    expect(summary.item_guid).toBe('abc')
    expect(playback.state.value.active).toBe(true)
    expect(playback.state.value.isResuming).toBe(true)
    expect(playback.state.value.startPosition).toBe(12)
    scope.stop()
  })

  it('says why start() is the wrong call on Android instead of doing nothing', async () => {
    // The two shells negotiate differently, and a silent no-op would look like a
    // playback that never began.
    const plugin = fakePlugin()
    window.Capacitor = { Plugins: { StreamarrPlayer: plugin } }

    const { playback, scope } = withPlayback()

    await expect(playback.start('abc')).rejects.toThrow(/open\(stream\)/)
    expect(plugin.load).not.toHaveBeenCalled()
    expect(playback.state.value.active).toBe(false)
    expect(playback.state.value.error).toMatch(/open\(stream\)/)
    scope.stop()
  })

  it('reports progress from plugin state events', async () => {
    const plugin = fakePlugin()
    window.Capacitor = { Plugins: { StreamarrPlayer: plugin } }
    const onProgress = vi.fn()

    const { playback, scope } = withPlayback({ onProgress })
    await playback.subscribe()
    await playback.open(stream)

    plugin.emit('player:state', { position: 4, duration: 600 })
    // Less than ten seconds of movement is not worth a report.
    expect(onProgress).not.toHaveBeenCalled()

    plugin.emit('player:state', { position: 21, duration: 600 })
    expect(onProgress).toHaveBeenCalledWith(21, 600)

    scope.stop()
  })

  it('treats a player error event as the end of the playback', async () => {
    const plugin = fakePlugin()
    window.Capacitor = { Plugins: { StreamarrPlayer: plugin } }

    const { playback, scope } = withPlayback()
    await playback.subscribe()
    await playback.open(stream)

    plugin.emit('player:error', { message: 'Decoder nicht verfügbar' })

    expect(playback.state.value.active).toBe(false)
    expect(playback.state.value.error).toBe('Decoder nicht verfügbar')
    scope.stop()
  })
})

describe('usesNativePlayback with an Android shell', () => {
  it('keeps books and games off the native player', () => {
    expect(usesNativePlayback({ isAndroid: true, contentType: 'book' })).toBe(false)
    expect(usesNativePlayback({ isAndroid: true, contentType: 'game' })).toBe(false)
  })

  it('plays video and audio natively', () => {
    expect(usesNativePlayback({ isAndroid: true, contentType: 'movie' })).toBe(true)
    expect(usesNativePlayback({ isAndroid: true, contentType: 'episode' })).toBe(true)
    expect(usesNativePlayback({ isAndroid: true, contentType: 'audio' })).toBe(true)
  })

  it('still answers false when no shell is named', () => {
    expect(usesNativePlayback({ contentType: 'movie' })).toBe(false)
  })
})
