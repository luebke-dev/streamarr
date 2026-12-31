import { describe, it, expect, vi, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { nextTick, reactive, ref } from 'vue'
const mockWindow = vi.hoisted(() => ({ desktop: false, show: vi.fn(), setFocus: vi.fn() }))
const mockMedia = vi.hoisted(() => ({ getMediaSummary: vi.fn(), inParty: false }))
vi.mock('src/features/library/mediaApi', () => ({ getMediaSummary: mockMedia.getMediaSummary }))
vi.mock('src/shared/devices/registerDevice', () => ({
  registerDeviceCapabilities: vi.fn(),
  resetDeviceCapabilityRegistration: vi.fn(),
}))
vi.mock('src/features/parties/party', () => ({
  usePartyStore: () => ({ isInParty: mockMedia.inParty }),
}))
vi.mock('src/platform/runtime', () => ({
  isAndroidApp: () => false,
  isDesktopApp: () => mockWindow.desktop,
}))
vi.mock('@tauri-apps/api/window', () => ({ getCurrentWindow: () => mockWindow }))

const mockWs = {
  isConnected: ref(false),
  send: vi.fn(),
  on: vi.fn(() => vi.fn()),
}

vi.mock('src/shared/api/useWebSocket', () => ({
  useWebSocket: () => mockWs,
}))

// Mock auth store
const mockAuthStore = reactive({ user: null, isAuthenticated: true })

vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => mockAuthStore,
}))

const api = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))

vi.mock('quasar/wrappers', () => ({
  boot: (fn) => fn,
}))

import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import bootRemoteControl from 'src/boot/remoteControl'

describe('useRemoteControlStore', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockWindow.desktop = false
    mockMedia.inParty = false
    mockWindow.show.mockResolvedValue(undefined)
    mockWindow.setFocus.mockResolvedValue(undefined)
    mockWs.isConnected.value = false
    mockWs.send.mockReturnValue(true)
    api.post.mockResolvedValue({ data: {} })
    api.get.mockResolvedValue({ data: { device: { device_id: 'x' }, capabilities: {} } })
    mockAuthStore.deviceId = 'controller-device'
    mockAuthStore.user = null
    setActivePinia(createPinia())
  })

  describe('initial state', () => {
    it('has no target device', () => {
      const store = useRemoteControlStore()
      expect(store.targetDevice).toBeNull()
    })

    it('has no player before a playback page registers', () => {
      expect(useRemoteControlStore().currentPlayer()).toBeUndefined()
    })
  })

  describe('computed: isControllingRemote / hasRemoteTarget', () => {
    it('isControllingRemote is false when no target device', () => {
      const store = useRemoteControlStore()
      expect(store.isControllingRemote).toBe(false)
    })

    it('isControllingRemote is true when target device is set', () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'd1', name: 'TV' }
      expect(store.isControllingRemote).toBe(true)
    })

    it('hasRemoteTarget is false when no target device', () => {
      const store = useRemoteControlStore()
      expect(store.hasRemoteTarget).toBe(false)
    })

    it('hasRemoteTarget is true when target device is set', () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'd1' }
      expect(store.hasRemoteTarget).toBe(true)
    })
  })

  describe('setTargetDevice', () => {
    it('sets the targetDevice state', () => {
      const store = useRemoteControlStore()
      const device = { device_id: 'tv-01', name: 'Living Room TV' }
      store.setTargetDevice(device)
      expect(store.targetDevice).toEqual(device)
    })
  })

  describe('loadTargetSession', () => {
    it('loads the native session contract for streamarr devices', async () => {
      const store = useRemoteControlStore()
      store.setTargetDevice({ device_id: 'living-room', name: 'Living Room' })
      api.get.mockResolvedValueOnce({
        data: {
          device: { device_id: 'living-room', is_ws_connected: true },
          capabilities: { supports_play_queue: true },
          now_playing: { media_title: 'Alien', is_playing: true },
        },
      })

      const session = await store.loadTargetSession()

      expect(session.now_playing.media_title).toBe('Alien')
      expect(store.targetSession).toEqual(session)
      expect(store.targetDevice.is_ws_connected).toBe(true)
      expect(api.get).toHaveBeenCalledWith('/api/devices/by-id/living-room/session')
    })

    it('skips native session loading for cast targets', async () => {
      const store = useRemoteControlStore()
      const session = await store.loadTargetSession({ id: 'cast-1', protocol: 'chromecast' })

      expect(session).toBeNull()
      expect(api.get).not.toHaveBeenCalled()
    })
  })

  describe('target capabilities', () => {
    it('derives volume, queue, and message support from native session capabilities', async () => {
      const store = useRemoteControlStore()
      store.setTargetDevice({ device_id: 'living-room', name: 'Living Room' })
      api.get.mockResolvedValueOnce({
        data: {
          device: { device_id: 'living-room' },
          capabilities: {
            supported_commands: ['pause', 'message', 'next'],
            supports_display_message: true,
            supports_play_queue: true,
            supports_volume_control: true,
          },
        },
      })

      await store.loadTargetSession()

      expect(store.supportedCommands).toEqual(['pause', 'message', 'next'])
      expect(store.supportsDisplayMessage).toBe(true)
      expect(store.supportsQueueControl).toBe(true)
      expect(store.supportsVolumeControl).toBe(true)
      expect(store.isCommandSupported('message')).toBe(true)
      expect(store.isCommandSupported('seek')).toBe(false)
    })

    it('requires both display-message capability and message command support', async () => {
      const store = useRemoteControlStore()
      store.setTargetDevice({ device_id: 'living-room', name: 'Living Room' })
      api.get.mockResolvedValueOnce({
        data: {
          device: { device_id: 'living-room' },
          capabilities: {
            supported_commands: ['pause'],
            supports_display_message: true,
          },
        },
      })

      await store.loadTargetSession()

      expect(store.supportsDisplayMessage).toBe(false)
    })

    it('derives native cast capabilities from target protocol metadata', () => {
      const store = useRemoteControlStore()
      store.setTargetDevice({
        id: 'cast-living-room',
        protocol: 'chromecast',
        is_cast_target: true,
      })

      expect(store.supportedCommands).toContain('volume')
      expect(store.supportsVolumeControl).toBe(true)
      expect(store.supportsQueueControl).toBe(true)
    })
  })

  describe('clearTargetDevice', () => {
    it('clears the targetDevice state', () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'tv-01' }
      store.clearTargetDevice()
      expect(store.targetDevice).toBeNull()
    })
  })

  describe('playbackOptionsForTarget', () => {
    it('uses registered streamarr device guid for backend capability lookup', () => {
      const store = useRemoteControlStore()
      expect(
        store.playbackOptionsForTarget({
          guid: 'device-guid',
          device_id: 'browser-1',
          protocol: 'streamarr',
        }),
      ).toEqual({ device_guid: 'device-guid' })
    })

    it('maps native cast protocols to playback profiles', () => {
      const store = useRemoteControlStore()
      expect(
        store.playbackOptionsForTarget({
          id: 'cast-living-room',
          protocol: 'chromecast',
        }),
      ).toEqual({ profile_id: 'chromecast' })
      expect(
        store.playbackOptionsForTarget({
          id: 'dlna-den',
          protocol: 'dlna',
        }),
      ).toEqual({ profile_id: 'dlna_generic' })
      expect(
        store.playbackOptionsForTarget({
          id: 'airplay-office',
          protocol: 'airplay',
        }),
      ).toEqual({ profile_id: 'browser' })
    })

    it('preserves explicit target playback profile', () => {
      const store = useRemoteControlStore()
      expect(
        store.playbackOptionsForTarget({
          id: 'custom-target',
          protocol: 'chromecast',
          playback_profile: 'living-room-custom',
        }),
      ).toEqual({ profile_id: 'living-room-custom' })
    })
  })

  describe('sendRemoteCommand', () => {
    it('returns false when no target device is set', async () => {
      const store = useRemoteControlStore()
      const result = await store.sendRemoteCommand('play')
      expect(result).toBe(false)
      expect(mockWs.send).not.toHaveBeenCalled()
    })

    it('posts streamarr device commands through the native device session API', async () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'd1' }

      const result = await store.sendRemoteCommand('pause')

      expect(result).toBe(true)
      expect(mockWs.send).not.toHaveBeenCalled()
      expect(api.post).toHaveBeenCalledWith('/api/devices/by-id/d1/commands', {
        command: 'pause',
        payload: {},
        from_device_id: 'controller-device',
      })
    })

    it('posts commands to native cast targets instead of using websocket', async () => {
      const store = useRemoteControlStore()
      store.targetDevice = {
        id: 'chromecast-living-room',
        name: 'Living Room Chromecast',
        protocol: 'chromecast',
      }

      const result = await store.sendRemoteCommand('volume', { level: 0.5 })

      expect(result).toBe(true)
      expect(mockWs.send).not.toHaveBeenCalled()
      expect(api.post).toHaveBeenCalledWith('/api/cast/targets/chromecast-living-room/commands', {
        command: 'volume',
        payload: { level: 0.5 },
      })
    })

    it('returns false when native cast target command fails', async () => {
      api.post.mockRejectedValueOnce(new Error('offline'))
      const store = useRemoteControlStore()
      store.targetDevice = {
        id: 'airplay-den',
        name: 'Den AirPlay',
        protocol: 'airplay',
      }

      const result = await store.sendRemoteCommand('pause')

      expect(result).toBe(false)
    })
  })

  describe('sendPlayMediaCommand', () => {
    it('posts play media through the native device session endpoint', async () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'x' }

      await store.sendPlayMediaCommand('movies', 'movie-guid', 'Batman', 'file-guid')

      expect(api.post).toHaveBeenCalledWith('/api/devices/by-id/x/play-media', {
        media_type: 'movies',
        media_guid: 'movie-guid',
        media_title: 'Batman',
        file_guid: 'file-guid',
        from_device_id: 'controller-device',
      })
    })
  })

  describe('sendPauseCommand', () => {
    it('sends pause command with empty payload', async () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'x' }

      await store.sendPauseCommand()

      expect(api.post).toHaveBeenCalledWith('/api/devices/by-id/x/commands', {
        command: 'pause',
        payload: {},
        from_device_id: 'controller-device',
      })
    })
  })

  describe('sendSeekCommand', () => {
    it('sends seek command with position payload', async () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'x' }

      await store.sendSeekCommand(300)

      expect(api.post).toHaveBeenCalledWith('/api/devices/by-id/x/commands', {
        command: 'seek',
        payload: { position: 300 },
        from_device_id: 'controller-device',
      })
    })
  })

  describe('sendMessageCommand', () => {
    it('posts display messages through the native device message endpoint', async () => {
      const store = useRemoteControlStore()
      store.targetDevice = { device_id: 'living-room' }

      const result = await store.sendMessageCommand({
        title: 'Heads up',
        text: 'Dinner is ready',
        timeoutSeconds: 12,
      })

      expect(result).toBe(true)
      expect(api.post).toHaveBeenCalledWith('/api/devices/by-id/living-room/message', {
        title: 'Heads up',
        text: 'Dinner is ready',
        timeout_seconds: 12,
        from_device_id: 'controller-device',
      })
    })
  })

  it('sends the music queue settings with a handoff without changing targets', async () => {
    const store = useRemoteControlStore()
    const music = { order: [1, 0], repeat: 'all', radio_seed: 'seed', local_only: true }
    await store.sendPlayCommand(
      ['first', 'second'],
      { mediaType: 'audio', startIndex: 0, startPositionSeconds: 0, music, ignored: true },
      { device_id: 'phone' },
    )
    expect(api.post).toHaveBeenCalledWith('/api/devices/by-id/phone/playing', {
      item_ids: ['first', 'second'],
      media_type: 'audio',
      music,
      start_index: 0,
      start_position_seconds: 0,
      play_command: 'play_now',
      from_device_id: 'controller-device',
    })
    expect(store.targetDevice).toBeNull()
  })

  it('keeps zero track indices and only sends music settings for audio', async () => {
    const store = useRemoteControlStore()
    store.targetDevice = { device_id: 'pc' }
    await store.sendPlayCommand(['movie'], {
      mediaSourceId: 'file',
      subtitleStreamIndex: 0,
      audioStreamIndex: 0,
      music: { repeat: 'one' },
    })
    expect(api.post).toHaveBeenCalledWith('/api/devices/by-id/pc/playing', {
      item_ids: ['movie'],
      media_source_id: 'file',
      subtitle_stream_index: 0,
      audio_stream_index: 0,
      play_command: 'play_now',
      from_device_id: 'controller-device',
    })
  })

  it('does not retarget the next song when a handoff command fails', async () => {
    const store = useRemoteControlStore()
    store.setTargetDevice({ device_id: 'laptop' })
    api.post.mockRejectedValueOnce(new Error('offline'))
    const sent = await store.sendPlayCommand(
      ['song'],
      { mediaType: 'audio' },
      { device_id: 'phone' },
    )
    expect(sent).toBe(false)
    expect(api.post).toHaveBeenCalledWith(
      '/api/devices/by-id/phone/playing',
      expect.objectContaining({ item_ids: ['song'], media_type: 'audio' }),
    )
    expect(store.targetDevice.device_id).toBe('laptop')
  })

  describe('boot handler (remote_control)', async () => {
    const video = 'ba9964de-92fb-4bdb-b498-c202332aff15'
    const song = 'eaa1a398-fb67-41d9-ae75-972ed24492e3'

    function registerBootHandler() {
      const router = { push: vi.fn() }
      bootRemoteControl({ router, app: { config: { globalProperties: { $t: (key) => key } } } })
      const call = mockWs.on.mock.calls.find(([event]) => event === 'remote_control')
      return { router, handler: call?.[1] }
    }

    function replaceVideo(type = 'episode') {
      mockAuthStore.user = { guid: 'same' }
      const { router, handler } = registerBootHandler()
      router.currentRoute = {
        value: { path: '/play/' + video, params: { id: video }, query: { type } },
      }
      router.replace = vi.fn()
      const play = vi.spyOn(useAudioPlayerStore(), 'play').mockResolvedValue(undefined)
      mockMedia.getMediaSummary.mockResolvedValue({
        media_type: 'SONGS',
        guid: song,
        title: 'Track',
      })
      const command = {
        command: 'play_command',
        from_user_id: 'same',
        payload: {
          item_ids: [song],
          play_command: 'play_now',
          media_type: 'audio',
          replace_media_id: video,
        },
      }
      return { router, handler, play, command }
    }

    it('can leave the confirmed episode for valid music on the same account', async () => {
      const { router, handler, play, command } = replaceVideo()
      await handler(command)
      expect(router.replace).toHaveBeenCalledWith({ path: '/media/' + video })
      expect(play).toHaveBeenCalledWith(
        expect.objectContaining({ guid: song }),
        expect.any(Array),
        undefined,
        0,
      )
    })

    it('keeps the existing video on stale, foreign or unconfirmed requests and in parties', async () => {
      const { router, handler, play, command } = replaceVideo()
      await handler({ ...command, from_user_id: 'different' })
      for (const id of [undefined, 'different']) {
        await handler({ ...command, payload: { ...command.payload, replace_media_id: id } })
      }
      mockMedia.getMediaSummary.mockResolvedValueOnce({ title: 'Wrong', media_type: 'MOVIES' })
      await handler(command)
      mockMedia.inParty = true
      await handler(command)
      mockMedia.inParty = false
      const pending = handler(command)
      router.currentRoute.value = { path: '/play/different' }
      await pending
      expect(router.replace).not.toHaveBeenCalled()
      expect(play).not.toHaveBeenCalled()
    })

    it('never replaces a game with music', async () => {
      const { router, handler, play, command } = replaceVideo('game')
      await handler(command)
      expect(router.replace).not.toHaveBeenCalled()
      expect(play).not.toHaveBeenCalled()
    })

    it('reinstalls exactly one receiver after login without a page reload', async () => {
      mockAuthStore.isAuthenticated = false
      const { router } = registerBootHandler()
      expect(mockWs.on).not.toHaveBeenCalled()
      mockAuthStore.user = { guid: 'one' }
      mockAuthStore.isAuthenticated = true
      await nextTick()
      const registrations = () => mockWs.on.mock.calls.map(([event]) => event)
      expect(registrations()).toEqual(['remote_control', 'library_time'])
      const [off, offNotice] = mockWs.on.mock.results.map((result) => result.value)
      mockAuthStore.isAuthenticated = false
      mockAuthStore.user = null
      await nextTick()
      expect(off).toHaveBeenCalledTimes(1)
      expect(offNotice).toHaveBeenCalledTimes(1)
      mockAuthStore.user = { guid: 'two' }
      mockAuthStore.isAuthenticated = true
      await nextTick()
      expect(registrations()).toEqual([
        'remote_control',
        'library_time',
        'remote_control',
        'library_time',
      ])
      const last = mockWs.on.mock.calls.findLast(([name]) => name === 'remote_control')[1]
      await last({ command: 'play_media', payload: { media_guid: 'item' }, from_user_id: 'one' })
      expect(router.push).not.toHaveBeenCalled()
      await last({ command: 'play_media', payload: { media_guid: 'item' }, from_user_id: 'two' })
      expect(router.push).toHaveBeenCalledTimes(1)
    })

    it('registers remote_control handler on the WebSocket', async () => {
      const { handler } = registerBootHandler()
      expect(handler).toBeTypeOf('function')
    })

    it('ignores commands from a different user', async () => {
      mockAuthStore.user = { guid: 'user-abc' }
      const { router, handler } = registerBootHandler()

      await handler({
        command: 'play',
        payload: { media_guid: 'movie-guid', media_type: 'movies' },
        from_device_id: 'other-device',
        from_user_id: 'user-xyz', // different user
      })

      expect(router.push).not.toHaveBeenCalled()
    })

    it('passes a single-use resolution only on a fresh same-account game command', async () => {
      const { handler, router } = replaceVideo()
      const store = useRemoteControlStore()
      const active = Promise.withResolvers()
      const check = vi.fn(() => active.promise)
      const stop = store.registerPlayer({ switchGame: check })
      const command = {
        command: 'play_game',
        from_user_id: 'same',
        payload: { media_guid: 'game', replace_media_id: video, resolution: '2560x1440' },
      }
      const start = vi.fn()
      router.replace.mockImplementation(() => start(store.takeRemoteGame('game')))
      await handler({ ...command, payload: { ...command.payload, resolution: 'bad' } })
      expect(check).not.toHaveBeenCalled()
      const opening = handler(command)
      await handler(command)
      expect(check).toHaveBeenCalledOnce()
      active.resolve(true)
      await opening
      expect(start).toHaveBeenCalledExactlyOnceWith(
        expect.objectContaining({ resolution: '2560x1440' }),
      )
      expect(store.takeRemoteGame('game')).toBeNull()
      expect(router.replace).toHaveBeenCalledWith({ path: '/play/game', query: { type: 'game' } })
      stop()
      await handler(command)
      expect(router.replace).toHaveBeenCalledOnce()
    })

    it('joins an existing game only from a free client for the same account', async () => {
      mockAuthStore.user = { guid: 'user-abc' }
      const { router, handler } = registerBootHandler()
      const command = {
        command: 'play_game',
        from_user_id: 'user-abc',
        payload: { media_guid: video, session_id: 'active' },
      }
      router.currentRoute = { value: { path: '/library' } }
      await handler({ ...command, from_user_id: 'different' })
      mockMedia.inParty = true
      await handler(command)
      mockMedia.inParty = false
      router.currentRoute.value = { path: '/play/already-open' }
      await handler(command)
      expect(router.push).not.toHaveBeenCalled()
      router.currentRoute.value = { path: '/library' }
      await handler(command)
      expect(router.push).toHaveBeenCalledExactlyOnceWith({
        path: '/play/' + video,
        query: { type: 'game', session: 'active', mode: 'join' },
      })
    })

    it('accepts play commands from the same user and navigates to the player', async () => {
      mockAuthStore.user = { guid: 'user-abc' }
      const { router, handler } = registerBootHandler()

      await handler({
        command: 'play',
        payload: { media_guid: 'movie-guid', media_type: 'movies' },
        from_device_id: 'phone-01',
        from_user_id: 'user-abc',
      })

      expect(router.push).toHaveBeenCalledWith({
        path: '/play/movie-guid',
        query: { type: 'movies' },
      })
    })

    it('waits until the desktop has been shown before mounting the player', async () => {
      mockAuthStore.user = { guid: 'user-abc' }
      mockWindow.desktop = true
      let shown
      mockWindow.show.mockImplementation(
        () =>
          new Promise((resolve) => {
            shown = resolve
          }),
      )
      const { router, handler } = registerBootHandler()
      const pending = handler({
        command: 'play_media',
        payload: { media_guid: 'episode' },
        from_user_id: 'user-abc',
      })
      await vi.waitFor(() => expect(mockWindow.show).toHaveBeenCalled())
      expect(router.push).not.toHaveBeenCalled()
      shown()
      await pending
      expect(router.push).toHaveBeenCalledOnce()
    })

    it('starts play_media from the library when no player is mounted', async () => {
      mockAuthStore.user = { guid: 'user-abc' }
      const { router, handler } = registerBootHandler()
      await handler({
        command: 'play_media',
        payload: { media_guid: 'episode-guid', media_type: 'episode' },
        from_user_id: 'user-abc',
        from_device_id: 'dolores',
      })
      expect(router.push).toHaveBeenCalledWith({
        path: '/play/episode-guid',
        query: { type: 'episode' },
      })
    })

    it('starts a play_command with the requested item and position', async () => {
      mockAuthStore.user = { guid: 'user-abc' }
      const { router, handler } = registerBootHandler()
      await handler({
        command: 'play_command',
        payload: { item_ids: ['one', 'two'], start_index: 1, start_position_seconds: 42 },
        from_user_id: 'user-abc',
        from_device_id: 'dolores',
      })
      expect(router.push).toHaveBeenCalledWith({
        path: '/play/two',
        query: { play_command: 'play_now', t: '42' },
      })
    })

    it('sends one start to the floating player and preserves the same route as a library start', async () => {
      mockAuthStore.user = { guid: 'same' }
      const { handler, router } = registerBootHandler()
      router.currentRoute = { value: { path: '/library' } }
      const store = useRemoteControlStore()
      const control = vi.fn()
      const disposeOld = store.registerPlayer({ control: vi.fn() })
      const dispose = store.registerPlayer({ control })
      disposeOld()
      const payload = {
        item_ids: ['first', 'second'],
        start_index: 1,
        start_position_seconds: 0,
        audio_stream_index: 0,
        subtitle_stream_index: 1,
        media_source_id: 'chosen-file',
      }
      const request = { command: 'play_command', payload, from_user_id: 'same' }
      await handler(request)
      expect(router.push).not.toHaveBeenCalled()
      dispose()
      await handler(request)
      const route = {
        path: '/play/second',
        query: {
          play_command: 'play_now',
          t: '0',
          audio_stream_index: '0',
          subtitle_stream_index: '1',
          media_source_id: 'chosen-file',
        },
      }
      expect(control).toHaveBeenCalledExactlyOnceWith('play_command', payload, route)
      expect(router.push).toHaveBeenCalledExactlyOnceWith(route)
    })

    it('ignores malformed starts instead of resuming or playing the first item', async () => {
      mockAuthStore.user = { guid: 'same' }
      const { handler, router } = registerBootHandler()
      const control = vi.fn()
      const release = useRemoteControlStore().registerPlayer({ control })
      for (const [command, payload] of [
        ['play', { media_guid: 17 }],
        ['play_media', {}],
        ['play_command', { item_ids: ['wrong'], start_index: 9 }],
      ]) {
        await handler({ command, payload, from_user_id: 'same' })
      }
      expect(control).not.toHaveBeenCalled()
      await handler({ command: 'play', from_user_id: 'same' })
      expect(control).toHaveBeenCalledExactlyOnceWith('play', {}, null)
      release()
      await handler({
        command: 'play_media',
        payload: { media_guid: 'movie', file_guid: 'chosen' },
        from_user_id: 'same',
      })
      expect(router.push).toHaveBeenCalledExactlyOnceWith({
        path: '/play/movie',
        query: { type: 'movie', media_source_id: 'chosen' },
      })
    })

    it('checks sender and permitted administrative commands before reaching a mounted player', async () => {
      mockAuthStore.user = { guid: 'same' }
      const { handler, router } = registerBootHandler()
      router.currentRoute = { value: { path: '/play/video' } }
      const control = vi.fn()
      useRemoteControlStore().registerPlayer({ control })
      await handler({ command: 'pause', from_user_id: 'other' })
      await handler({
        command: 'seek',
        from_user_id: 'other',
        admin_control: true,
        payload: { position: 15 },
      })
      await handler({ command: 'pause', from_user_id: 'other', admin_control: true })
      await handler({ command: 'resume', from_user_id: 'same' })
      expect(control.mock.calls).toEqual([
        ['pause', {}, null],
        ['resume', {}, null],
      ])
    })

    it('discards a delayed video start after leaving the account', async () => {
      mockAuthStore.user = { guid: 'first' }
      mockWindow.desktop = true
      const shown = Promise.withResolvers()
      mockWindow.show.mockReturnValue(shown.promise)
      const { router, handler } = registerBootHandler()
      const opening = handler({
        command: 'play_media',
        payload: { media_guid: 'episode' },
        from_user_id: 'first',
      })
      mockAuthStore.user = { guid: 'second' }
      shown.resolve()
      await opening
      expect(router.push).not.toHaveBeenCalled()
    })

    it('leaves an active player to its own play_command receiver', async () => {
      mockAuthStore.user = { guid: 'user-abc' }
      const { router, handler } = registerBootHandler()
      router.currentRoute = { value: { path: '/play/current' } }
      await handler({
        command: 'play_command',
        payload: { item_ids: ['next'] },
        from_user_id: 'user-abc',
      })
      expect(router.push).not.toHaveBeenCalled()
    })

    it('rejects a command with no sender when no user is logged in', async () => {
      mockAuthStore.user = null
      const { router, handler } = registerBootHandler()
      await handler({ command: 'play_media', payload: { media_guid: 'movie' } })
      expect(router.push).not.toHaveBeenCalled()
    })

    it('ignores commands when user is not logged in (no auth user)', async () => {
      mockAuthStore.user = null
      const { router, handler } = registerBootHandler()

      await handler({
        command: 'play',
        payload: { media_guid: 'movie-guid' },
        from_device_id: 'phone-01',
        from_user_id: 'user-xyz',
      })

      expect(router.push).not.toHaveBeenCalled()
    })
  })
})
