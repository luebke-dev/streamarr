import { shallowMount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { providePartyConnection } from 'src/features/parties/usePartyWebSocket'
import { createI18n } from 'vue-i18n'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, it, vi } from 'vitest'
import { Dialog, Notify } from 'quasar'
import { api } from 'src/shared/api/client'
import { getMediaAvailability } from 'src/features/library/mediaService'
import PlayPage from 'src/features/playback/PlayPage.vue'

vi.mock('quasar', async (original) => ({
  ...(await original()),
  Dialog: { create: vi.fn() },
  Notify: { create: vi.fn() },
}))
vi.mock('src/features/library/mediaService', async (original) => ({
  ...(await original()),
  getItemSubtitles: vi.fn(async () => []),
  getMediaUserData: vi.fn(async () => ({})),
  getItemSubtitleContent: vi.fn(async () => 'caption'),
  getMediaAvailability: vi.fn(),
}))
const play = vi.hoisted(() => vi.fn())
vi.mock('src/features/playback/usePlay', async (original) => ({
  ...(await original()),
  startPlayback: play,
  getMediaStreams: async () => ({ streams: [] }),
  getTrickplayManifest: async () => ({ sprites: [] }),
}))

const checkContent = vi.hoisted(() => vi.fn())
vi.mock('src/features/playback/usePlaybackBootstrap', () => ({
  usePlaybackBootstrap: () => ({ checkContent }),
}))

afterEach(() => vi.unstubAllGlobals())

async function mountEpisode() {
  checkContent.mockClear()
  vi.stubGlobal('WebSocket', { OPEN: 1 })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/play/:id', component: PlayPage }],
  })
  await router.push('/play/test?type=episode')
  // MainLayout owns the party connection across player navigations.
  const layout = shallowMount(
    {
      setup() {
        providePartyConnection()
        return () => h(PlayPage)
      },
    },
    {
      global: {
        stubs: { PlayPage: false },
        plugins: [createPinia(), router, createI18n({ legacy: false, missingWarn: false })],
      },
    },
  )
  const view = { vm: layout.getComponent(PlayPage).vm, unmount: () => layout.unmount() }
  view.vm.authStore.fetchPlaybackPreferences = vi.fn().mockResolvedValue({})
  return { view, router }
}

it('initializes the page including native skip watchers before playback', async () => {
  const { view } = await mountEpisode()
  expect(checkContent).toHaveBeenCalledOnce()
  view.unmount()
})

it('passes the original Video.js player and track event target to the controls', async () => {
  const { view } = await mountEpisode()
  const tracks = {}
  const player = { tracks }
  try {
    view.vm.videoJsPlayer = player
    expect(view.vm.playerControlState.player).toBe(player)
    expect(view.vm.playerControlState.player.tracks).toBe(tracks)
  } finally {
    view.vm.videoJsPlayer = null
    view.unmount()
  }
})

it('releases the playback token, positions and remote controls when leaving the player', async () => {
  const { view } = await mountEpisode()
  const store = view.vm.videoPlayerStore
  store.playToken = 'old'
  store.transcodeStartPosition = 100
  store.streamPosition = 50
  store.status = 'streamable'
  view.unmount()
  expect(store.playToken).toBe('')
  expect(store.realPosition).toBe(0)
  expect(store.status).toBe('')
  expect(store.startPlayback()).toBeUndefined()
  expect(store.seek(17)).toBeUndefined()
})

it.each(['native-streaming', 'streamable'])(
  'uses the parent show for favorites and the exact episode position for recognition in %s',
  async (mode) => {
    const { view } = await mountEpisode()
    const page = view.vm
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { is_favorited: true } })
    try {
      page.nativePlayer.stop = vi.fn().mockResolvedValue(null)
      page.nativePlayer.tracks = vi.fn().mockResolvedValue(null)
      page.contentInfo = { show_guid: 'parent-series' }
      page.loading = false
      page.status = mode
      page.nativePlayer.state.value = {
        active: true,
        loaded: true,
        paused: true,
        position: 72.25,
        duration: 300,
      }
      page.transcodeStartPosition = 60
      page.streamPosition = 18.5
      await page.overlayActions['toggle-favorite']()
      expect(post).toHaveBeenCalledWith('/api/favorites/shows/parent-series')
      expect(page.overlayProps.mediaState.isFavorited).toBe(true)
      const pending = Promise.withResolvers()
      post.mockReturnValue(pending.promise)
      const request = page.overlayActions['identify-song']()
      await page.overlayActions['identify-song']()
      expect(post.mock.calls.filter(([url]) => url.endsWith('identify-song'))).toEqual([
        [
          '/api/play/test/identify-song',
          null,
          { params: { position: mode === 'native-streaming' ? 72.25 : 78.5 } },
        ],
      ])
      expect(page.overlayProps.mediaState.identifyingLoading).toBe(true)
      pending.resolve({ data: { status: 'identified', song: { title: 'Test signal' } } })
      await request
      expect(page.identifiedSong.title).toBe('Test signal')
      expect(page.showSongDialog).toBe(true)
      expect(page.overlayProps.mediaState.identifyingLoading).toBe(false)
      page.overlayActions['report-problem']()
      expect(page.showReportDialog).toBe(true)
    } finally {
      view.unmount()
      post.mockRestore()
    }
  },
)

it('ignores a delayed song result after moving to another episode', async () => {
  const { view, router } = await mountEpisode()
  const pending = Promise.withResolvers()
  const post = vi.spyOn(api, 'post').mockReturnValue(pending.promise)
  try {
    const request = view.vm.overlayActions['identify-song']()
    await router.push('/play/another?type=episode')
    pending.resolve({ data: { status: 'identified', song: { title: 'Previous result' } } })
    await request
    expect(view.vm.identifiedSong).toBeNull()
    expect(view.vm.showSongDialog).toBe(false)
    expect(view.vm.overlayProps.mediaState.identifyingLoading).toBe(false)
  } finally {
    view.unmount()
    post.mockRestore()
  }
})

it('saves a paused native episode before switching to the requested game on the same route', async () => {
  const { view, router } = await mountEpisode()
  const page = view.vm
  const save = Promise.withResolvers()
  const post = vi.spyOn(api, 'post').mockReturnValue(save.promise)
  try {
    page.authStore.user = { guid: 'owner' }
    page.loading = false
    page.status = 'native-streaming'
    page.nativePlayer.fetchTracks = vi.fn().mockResolvedValue([])
    page.nativePlayer.stop = vi.fn().mockResolvedValue({ position: 922 })
    page.nativePlayer.state.value = {
      active: true,
      loaded: true,
      paused: true,
      itemGuid: 'test',
      position: 922,
      duration: 3000,
    }
    const before = router.currentRoute.value
    const start = () =>
      page.remoteControlStore.openRemoteGame(
        router,
        { media_guid: 'game', replace_media_id: 'test' },
        true,
        () => before === router.currentRoute.value,
      )
    expect(await page.switchVideoToGame('previous', () => true)).toBe(false)
    const opening = start()
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/play/test')
    expect(post).toHaveBeenCalledWith(
      '/api/viewing-history/test/stopped',
      expect.objectContaining({ position_seconds: 922, media_type: 'episode', is_paused: true }),
    )
    save.resolve({ data: {} })
    await opening
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/play/game?type=game')
    expect(page.remoteGame).toEqual({ id: 'game', owner: 'owner', resolution: 'auto' })
    expect(page.nativePlayer.stop).toHaveBeenCalledOnce()
    expect(page.remoteControlStore.takeRemoteGame('game')).toBeNull()
  } finally {
    view.unmount()
    post.mockRestore()
  }
})

it.each(['accept', 'cancel', 'save failure'])(
  'guards switching out of a playing video (%s)',
  async (mode) => {
    const { view } = await mountEpisode()
    const page = view.vm
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
    if (mode === 'save failure') post.mockRejectedValue(new Error('offline'))
    const notify = Notify.create.mockReset().mockReturnValue(vi.fn())
    const prompt = Dialog.create.mockReset().mockImplementation(() => ({
      onOk(fn) {
        if (mode !== 'cancel') fn()
        return this
      },
      onDismiss(fn) {
        fn()
      },
    }))
    try {
      page.authStore.user = { guid: 'owner' }
      page.status = 'streamable'
      page.loading = false
      page.videoDuration = 1500
      page.videoJsPlayer = { paused: () => false, ended: () => false, currentTime: () => 310 }
      const selected = await page.switchVideoToGame('test', () => true)
      expect(prompt).toHaveBeenCalledOnce()
      expect(selected).toBe(mode === 'accept')
      expect(post).toHaveBeenCalledTimes(mode === 'cancel' ? 0 : 1)
      expect(notify).toHaveBeenCalledTimes(mode === 'save failure' ? 1 : 0)
    } finally {
      view.unmount()
      vi.restoreAllMocks()
    }
  },
)

it.each([false, true])('handles native episode completion with cancellation %s', async (cancel) => {
  const { view, router } = await mountEpisode()
  const page = view.vm
  page.status = 'native-streaming'
  page.loading = false
  page.nextEpisodeData = { guid: 'next', title: 'Second episode' }
  page.cancelAdvance = cancel
  page.nativePlayer.state.value = { itemGuid: 'test', ended: true, position: 100 }
  await flushPromises()
  expect(router.currentRoute.value.path).toBe(cancel ? '/play/test' : '/play/next')
  view.unmount()
})

it('advances at an automatic outro marker before the final 25 seconds', async () => {
  const { view, router } = await mountEpisode()
  const page = view.vm
  page.status = 'native-streaming'
  page.loading = false
  page.nextEpisodeData = { guid: 'next', title: 'Second episode' }
  page.nativePlayer.fetchTracks = vi.fn().mockResolvedValue([])
  page.markers = [{ marker_type: 'outro', start: 1300, end: 1500 }]
  page.playbackPrefs = { skip_outro_mode: 'auto' }
  page.videoDuration = 1500
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/play/test')
  page.nativePlayer.state.value = { itemGuid: 'test', loaded: true, position: 1301, duration: 1500 }
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/play/next')
  view.unmount()
})

vi.mock('src/features/downloads/offlineLibrary', () => ({
  offlineItem: vi.fn(() => ({ key: 'local-key' })),
  describeDownload: async (item) => item,
  checkDownloads: async () => true,
}))
vi.mock('src/platform/nativeOffline', () => ({
  localPlaybackUrl: vi.fn(),
}))

it('ignores a confirmed dialog if the player changed state while it was open', async () => {
  const { view } = await mountEpisode()
  let confirm, dismiss
  const dialog = {
    hide: vi.fn(() => dismiss()),
    onOk(fn) {
      confirm = fn
      return this
    },
    onDismiss(fn) {
      dismiss = fn
    },
  }
  Dialog.create.mockReset().mockReturnValue(dialog)
  try {
    view.vm.status = 'streamable'
    const result = view.vm.presentPlayerDialog({ title: 'Switch' })
    expect(await view.vm.presentPlayerDialog({ title: 'Duplicate' })).toBe(false)
    confirm()
    view.vm.status = 'loading'
    view.vm.status = 'streamable'
    expect(await result).toBe(false)
    expect(Dialog.create).toHaveBeenCalledOnce()
    expect(dialog.hide).toHaveBeenCalled()
  } finally {
    view.unmount()
  }
})

it('releases a late offline video after the player closes and rejects a different source', async () => {
  const { view, router } = await mountEpisode()
  router.currentRoute.value.query.offline = '1'
  const page = view.vm
  const entry = { url: 'blob:first', item: { file_guid: 'first' } }
  const pending = Promise.withResolvers()
  const release = vi.fn()
  page.offlineStore.releaseObjectUrl = release
  page.offlineStore.createObjectUrlForMedia = vi
    .fn()
    .mockResolvedValueOnce(entry)
    .mockReturnValueOnce(pending.promise)
  expect(await page.offline.tryOfflinePlayback('different')).toBeNull()
  expect(release).toHaveBeenCalledWith('test', entry.url)
  const late = page.offline.tryOfflinePlayback('first')
  view.unmount()
  pending.resolve(entry)
  expect(await late).toBeNull()
  expect(release).toHaveBeenCalledTimes(2)
})

it('prefers a permitted local copy on a normal online play route', async () => {
  const { localPlaybackUrl } = await import('src/platform/nativeOffline')
  const { view } = await mountEpisode()
  const page = view.vm
  page.nativeSurfaceRequested = true
  page.offlineStore.fetchManifest = vi.fn()
  page.offlineStore.findManifestItem = vi
    .fn()
    .mockReturnValue({ status: 'ready', file_guid: 'file' })
  localPlaybackUrl.mockResolvedValueOnce('file:///movie.mp4')
  expect(await page.offline.tryOfflinePlayback('alternate')).toBeNull()
  expect(await page.offline.tryOfflinePlayback('file')).toMatchObject({
    direct_file_url: 'file:///movie.mp4',
    offlineKey: 'local-key',
  })
  localPlaybackUrl.mockResolvedValueOnce(null)
  expect(await page.offline.tryOfflinePlayback()).toBeNull()
  page.offlineStore.findManifestItem.mockReturnValue(null)
  expect(await page.offline.tryOfflinePlayback()).toBeNull()
  expect(localPlaybackUrl).toHaveBeenCalledTimes(2)
  view.unmount()
})

it('uses the normal player offline without fetching a server manifest', async () => {
  const { localPlaybackUrl } = await import('src/platform/nativeOffline')
  const { view, router } = await mountEpisode()
  vi.stubGlobal('Capacitor', { isNativePlatform: () => true, getPlatform: () => 'android' })
  router.currentRoute.value.meta.localOnly = true
  const page = view.vm
  page.nativeSurfaceRequested = true
  page.offlineStore.fetchManifest = vi.fn()
  localPlaybackUrl.mockResolvedValueOnce('file:///saved.mp4')
  expect(await page.offline.tryOfflinePlayback()).toMatchObject({
    direct_file_url: 'file:///saved.mp4',
  })
  expect(page.offlineStore.fetchManifest).not.toHaveBeenCalled()
  view.unmount()
})

it.each([403, 404])(
  'releases a failed HLS recovery once without starting another session after HTTP %i',
  async (status) => {
    const { view } = await mountEpisode()
    const page = view.vm
    const get = vi.spyOn(api, 'get').mockResolvedValue({ status, data: {} })
    const stop = vi.spyOn(api, 'delete').mockResolvedValue({ data: {} })
    vi.useFakeTimers()
    try {
      page.playbackPrefs = {}
      page.status = 'streamable'
      page.loading = false
      page.session.negotiatedOptions.value = { media_source_id: 'source' }
      play.mockReset().mockResolvedValue({ session_id: 'pending', token: 'test-token' })
      expect(page.retryTransport({ code: 2 }, 72, false)).toBe(true)
      await vi.advanceTimersByTimeAsync(45000)
      expect(play).toHaveBeenCalledOnce()
      const probes = get.mock.calls.filter(([url]) => url.endsWith('/playlist.m3u8'))
      expect(probes).toHaveLength(status === 403 ? 1 : 30)
      expect(page.status).toBe('error')
      expect(page.recovery.waiting.value).toBe(false)
      expect(page.sessionId).toBe('')
      expect(page.playToken).toBe('')
      expect(stop).toHaveBeenCalledWith(
        '/api/stream/pending',
        expect.objectContaining({
          params: { delete_library_file: false },
          headers: { Authorization: 'Bearer test-token' },
        }),
      )
    } finally {
      view.unmount()
      get.mockRestore()
      vi.useRealTimers()
      const stopRequests = stop.mock.calls.length
      stop.mockRestore()
      expect(stopRequests).toBe(1)
    }
  },
)

it.each(['browser', 'android'])(
  'resumes %s after a temporary server failure at the interrupted position',
  async (platform) => {
    const { view, router } = await mountEpisode()
    const page = view.vm
    const android = platform === 'android'
    vi.useFakeTimers()
    try {
      page.playbackPrefs = {}
      page.videoDuration = 1500
      page.status = android ? 'native-streaming' : 'streamable'
      page.loading = false
      page.nativeSurfaceRequested = android
      page.session.negotiatedOptions.value = { media_source_id: 'source' }
      page.nativePlayer.subscribe = vi.fn()
      page.nativePlayer.open = vi.fn()
      play
        .mockReset()
        .mockRejectedValueOnce({ response: { status: 503 } })
        .mockResolvedValueOnce({
          direct_file_url: 'https://example.test/fixture.mp4',
          duration: 1500,
          token: 'play',
        })
      if (android) {
        page.nativePlayer.state.value = {
          itemGuid: 'test',
          error: 'network',
          errorCode: 2001,
          position: 72,
          paused: true,
          ended: true,
        }
        await view.vm.$nextTick()
      } else {
        expect(page.retryTransport({ code: 2 }, 72, false)).toBe(true)
        page.handleBrowserEnd()
      }
      await vi.advanceTimersByTimeAsync(3100)
      await flushPromises()
      expect(play).toHaveBeenCalledTimes(2)
      expect(play).toHaveBeenLastCalledWith('test', expect.objectContaining({ start_position: 72 }))
      expect(router.currentRoute.value.path).toBe('/play/test')
      if (android)
        expect(page.nativePlayer.open).toHaveBeenCalledWith(
          expect.objectContaining({ startPosition: 72, startPaused: true }),
        )
      else expect(page.lastPosition).toBe(72)
    } finally {
      view.unmount()
      vi.useRealTimers()
    }
  },
)

it.each(['searching', 'downloading'])('waits for import during desktop %s', async (status) => {
  const { view } = await mountEpisode()
  try {
    const page = view.vm
    page.nativePlayer.start = vi.fn().mockResolvedValue({
      play_action: { status, download_phase: status, download_progress: 17 },
    })
    await page.session.startNativePlayback(null)
    expect(page.status).toBe('downloading')
    expect(page.preparation.downloadPhase).toBe(status)
    expect(page.preparation.downloadProgress).toBe(17)
    expect(page.loading).toBe(false)
    expect(page.nativePlayer.start).toHaveBeenCalledOnce()
  } finally {
    view.unmount()
  }
})

it.each([{ status: 'downloadable' }, { status: 'downloading', download_phase: 'preparing' }])(
  'claims the selected episode after its initial search returns $status',
  async (found) => {
    vi.useFakeTimers()
    const { view } = await mountEpisode()
    const get = vi.spyOn(api, 'get').mockResolvedValue({ data: {} })
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
    try {
      play
        .mockReset()
        .mockResolvedValueOnce({ status: 'searching', download_phase: 'searching' })
        .mockResolvedValueOnce({ status: 'downloading', download_phase: 'queued' })
      getMediaAvailability.mockResolvedValueOnce(found).mockResolvedValue({
        status: 'downloading',
        download_phase: 'downloading',
        download_progress: 8,
      })
      await view.vm.startPlayback()
      expect(view.vm.preparation.downloadPhase).toBe('searching')
      await vi.advanceTimersByTimeAsync(5000)
      expect(play).toHaveBeenCalledTimes(2)
      expect(play.mock.calls.map(([id]) => id)).toEqual(['test', 'test'])
      expect(view.vm.preparation.downloadPhase).toBe('queued')
      await vi.advanceTimersByTimeAsync(15000)
      expect(view.vm.preparation.downloadProgress).toBe(8)
      expect(play).toHaveBeenCalledTimes(2)
    } finally {
      view.unmount()
      play.mockReset()
      getMediaAvailability.mockReset()
      get.mockRestore()
      post.mockRestore()
      vi.useRealTimers()
    }
  },
)

it('waits for an explicit source confirmation, ignores double clicks and forgets it on navigation', async () => {
  const { view, router } = await mountEpisode()
  const page = view.vm
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: {} })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
  try {
    const warning = { kind: 'cam', source_id: 'chosen-release', download: true }
    play
      .mockReset()
      .mockResolvedValueOnce({ status: 'confirm_quality', quality_warning: warning })
      .mockResolvedValueOnce({ status: 'downloading', download_phase: 'queued' })
    await page.startPlayback()
    expect(page.status).toBe('confirm_quality')
    expect(page.loading).toBe(false)
    expect(page.preparation.qualityWarning).toEqual(warning)
    expect(play).toHaveBeenCalledOnce()
    expect(play.mock.calls[0][1]).not.toHaveProperty('confirmed_quality')
    await Promise.all([page.acceptQuality(), page.acceptQuality()])
    expect(play).toHaveBeenCalledTimes(2)
    expect(play).toHaveBeenLastCalledWith(
      'test',
      expect.objectContaining({ confirmed_quality: 'chosen-release' }),
    )
    expect(page.status).toBe('downloading')
    expect(page.preparation.downloadPhase).toBe('queued')
    page.nativePlayer.start = vi.fn().mockResolvedValue({ play_action: { status: 'no-release' } })
    await page.session.startNativePlayback(null)
    expect(page.nativePlayer.start.mock.lastCall[2]).toMatchObject({
      confirmedQuality: 'chosen-release',
    })
    await router.replace('/play/next?type=episode')
    await flushPromises()
    expect(page.preparation.qualityWarning).toBeNull()
    await page.session.startNativePlayback(null)
    expect(page.nativePlayer.start.mock.lastCall[2].confirmedQuality).toBeNull()
  } finally {
    view.unmount()
    play.mockReset()
    get.mockRestore()
    post.mockRestore()
  }
})

it('asks before opening an offline CAM copy without going online on confirmation', async () => {
  const { localPlaybackUrl } = await import('src/platform/nativeOffline')
  const { offlineItem } = await import('src/features/downloads/offlineLibrary')
  const { view, router } = await mountEpisode()
  const page = view.vm
  try {
    vi.stubGlobal('__TAURI_INTERNALS__', {})
    const route = router.currentRoute.value
    route.meta.localOnly = true
    route.query.t = '59'
    page.offlineStore.fetchManifest = vi.fn()
    page.nativePlayer.start = vi.fn()
    page.nativePlayer.stop = vi.fn()
    play.mockReset()
    const qualityWarning = { source_id: 'cam-1', kind: 'cam', download: false }
    offlineItem.mockReturnValue({ guid: 'test', key: 'local-key', type: 'episode', qualityWarning })
    localPlaybackUrl.mockResolvedValue('file:///offline.mkv')
    await page.checkContent()
    expect(page.status).toBe('confirm_quality')
    expect(page.preparation.qualityWarning).toEqual(qualityWarning)
    expect(page.nativePlayer.start).not.toHaveBeenCalled()
    await page.acceptQuality()
    expect(page.nativePlayer.start).toHaveBeenCalledExactlyOnceWith('test', 59, {
      offlineKey: 'local-key',
    })
    expect(page.offlineStore.fetchManifest).not.toHaveBeenCalled()
    expect(play).not.toHaveBeenCalled()
  } finally {
    view.unmount()
    offlineItem.mockReset()
    localPlaybackUrl.mockReset()
  }
})

it('keeps the confirmed browser output on track changes and seeks, then allows full source quality', async () => {
  const { view } = await mountEpisode()
  const page = view.vm
  const get = vi.spyOn(api, 'get').mockResolvedValue({ status: 200, data: {} })
  const post = vi.spyOn(api, 'post')
  const respond = (id, resolution) =>
    post.mockResolvedValueOnce({
      data: {
        session_id: id,
        token: 'test-play',
        media_source_id: 'wide',
        playback_method: 'transcode',
        stream_info: {
          client_capabilities: { max_resolution: '4k', max_bitrate: 4000000 },
          source_file: { file_guid: 'wide' },
          transcoding: { resolution, max_height: 2160 },
        },
      },
    })
  try {
    page.currentMediaSourceId = 'wide'
    page.transcodeStartPosition = 100
    respond('one', '1280x720')
    await page.handleQualityChange({ source: 'transcode', height: 720 })
    expect(page.playerControlState.streamInfo.transcoding.resolution).toBe('1280x720')
    expect(page.playbackMethod).toBe('transcode')
    respond('two', '1280x720')
    await page.handleAudioTrackChange(1)
    respond('three', '1280x720')
    await page.handleSeek(10)
    expect(post).toHaveBeenCalledTimes(3)
    expect(post.mock.calls.at(-1)[2].params.client_max_resolution).toBe('4k')
    expect(post.mock.calls.at(-1)[2].params.client_max_bitrate).toBe(4000000)
    for (const [, , config] of post.mock.calls) {
      expect(config.params).toMatchObject({ resolution: '1280x720', media_source_id: 'wide' })
    }
    respond('four', null)
    await page.handleQualityChange({ source: 'file', file_guid: 'wide', height: 2160 })
    expect(post.mock.calls.at(-1)[2].params).not.toHaveProperty('resolution')
    expect(page.playerControlState.streamInfo.transcoding.resolution).toBeNull()
    // A replacement session without a ready playlist cannot become the active quality.
    respond(null, '854x480')
    await page.handleQualityChange({ source: 'transcode', height: 480 })
    expect(page.sessionId).toBe('four')
    expect(page.playerControlState.streamInfo.transcoding.resolution).toBeNull()
  } finally {
    page.sessionId = null
    page.playToken = null
    view.unmount()
    post.mockRestore()
    get.mockRestore()
  }
})

it.each(['navigate', 'unmount'])('drops old Android subtitle work on %s', async (action) => {
  const { setNativePlayerFactory, resetNativePlayer } = await import('src/platform/nativePlayer')
  const { getItemSubtitles, getItemSubtitleContent } =
    await import('src/features/library/mediaService')
  const { view, router } = await mountEpisode()
  const page = view.vm
  const subtitle = Promise.withResolvers()
  vi.stubGlobal('Capacitor', { isNativePlatform: () => true, getPlatform: () => 'android' })
  setNativePlayerFactory(() => ({ negotiation: 'ui' }))
  try {
    page.playbackPrefs = {}
    page.nativePlayer.subscribe = vi.fn()
    const open = (page.nativePlayer.open = vi.fn())
    page.offlineStore.fetchManifest = vi.fn()
    page.offlineStore.findManifestItem = vi.fn().mockReturnValue(null)
    play.mockReset().mockResolvedValueOnce({
      status: 'ready',
      direct_play: true,
      direct_file_url: 'https://example.test/first.mp4',
      token: 'old',
      duration: 300,
    })
    getItemSubtitles.mockReturnValueOnce(subtitle.promise)
    getItemSubtitleContent.mockClear()
    const starting = page.startPlayback()
    await flushPromises()
    expect(getItemSubtitles).toHaveBeenLastCalledWith('test')
    if (action === 'unmount') view.unmount()
    else await router.replace('/play/next?type=episode')
    subtitle.resolve([{ id: 42 }])
    await starting
    expect(getItemSubtitleContent).not.toHaveBeenCalled()
    expect(open).not.toHaveBeenCalled()
  } finally {
    resetNativePlayer()
    if (action !== 'unmount') view.unmount()
  }
})
