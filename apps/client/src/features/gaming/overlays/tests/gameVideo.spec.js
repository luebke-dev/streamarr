const api = vi.hoisted(() => ({
  get: async (path) => ({
    data: path.startsWith('/api/overlays/')
      ? new Blob(['poster'], { type: 'image/jpeg' })
      : { next_episode: { guid: 'second' } },
  }),
}))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { shallowRef } from 'vue'
import GameVideo from 'src/features/gaming/overlays/GameVideo.vue'

vi.mock('src/shared/session/auth', () => ({
  useAuthStore: () => ({ fetchPlaybackPreferences: async () => ({ skip_intro_mode: 'button' }) }),
}))
vi.mock('src/platform/nativePlayer', () => ({
  getNativePlayer: () => ({ playbackExtras: mocks.playbackExtras }),
}))
const mocks = vi.hoisted(() => ({
  getMediaItem: vi.fn(async () => ({ media_type: 'ALBUMS', title: 'Album' })),
  getMyDevices: vi.fn(),
  playbackExtras: vi.fn(async () => {}),
  startPlayback: vi.fn(),
  releaseStreamSession: vi.fn(async () => {}),
  getPlaylistUrl: () => 'playlist',
  getContinueWatching: vi.fn(),
  getShowResume: vi.fn(),
  saveViewingHistory: vi.fn(async () => {}),
}))
const player = {
  state: shallowRef({}),
  subscribe: vi.fn(),
  fetchTracks: vi.fn(async () => ({ audio: [{ id: 2, label: 'Deutsch' }], subtitles: [] })),
  selectAudioTrack: vi.fn(),
  open: vi.fn(),
  setPaused: vi.fn(),
  seek: vi.fn(),
  stop: vi.fn(),
}
vi.mock('src/features/playback/native/useNativePlayback', () => ({
  useNativePlayback: (options) => Object.assign(player, options),
}))
vi.mock('src/features/playback/usePlay', () => mocks)
vi.mock('src/features/playback/progress/historyApi', async (original) => ({
  ...(await original()),
  ...mocks,
}))
vi.mock('src/shared/devices/deviceApi', () => mocks)

it('resumes an episode and releases only the video session on close', async () => {
  mocks.getContinueWatching.mockResolvedValue([
    { episode_guid: 'ep', progress_seconds: 91, show_title: 'Series' },
  ])
  mocks.startPlayback.mockResolvedValue({
    session_id: 'series-session',
    token: 'token',
    start_position: 91,
    markers: [{ marker_type: 'intro', start: 100, end: 120 }],
  })
  const view = mount(GameVideo, {
    global: {
      mocks: { $t: (key) => key },
      stubs: {
        QBtn: false,
        QList: false,
        QSpinner: true,
        QIcon: false,
      },
    },
  })
  expect(view.vm.volumeIcon).toBe('mdi-volume-high')
  view.vm.mixer = !view.vm.mixer
  await view.vm.$nextTick()
  expect(view.findAll('.mix-row')).toHaveLength(1)
  await view.get('.mix-row input').setValue('45')
  expect(view.emitted('game-volume').at(-1)).toEqual([0.45])
  view.vm.mixer = !view.vm.mixer
  await view.vm.$nextTick()
  await view.vm.toggle()
  await view.get('.q-item').trigger('click')
  await flushPromises()
  expect(player.open).toHaveBeenCalledWith(
    expect.objectContaining({
      gameOverlay: true,
      itemGuid: 'ep',
      startPosition: 91,
      streamOffset: 91,
    }),
  )
  player.state.value = { position: 105, duration: 1000, loaded: true }
  await flushPromises()
  const bar = view.get('.video-controls')
  await bar.get('.video-skip').trigger('click')
  expect(player.seek).toHaveBeenCalledWith(120)
  await bar.get('[aria-label="+10 s"]').trigger('click')
  expect(player.seek).toHaveBeenCalledWith(10, true)
  await bar.get('.play-video').trigger('click')
  expect(player.setPaused).toHaveBeenCalledWith(true)
  view.vm.mixer = !view.vm.mixer
  await view.vm.$nextTick()
  const [game, video] = view.findAll('.mix-row input')
  await game.setValue('35')
  await video.setValue('65')
  expect(view.emitted('game-volume').at(-1)).toEqual([0.35])
  expect(mocks.playbackExtras).toHaveBeenCalledWith({ itemGuid: 'ep', videoVolume: 0.65 })
  await view.findAll('.mix-row button')[1].trigger('click')
  expect(mocks.playbackExtras).toHaveBeenLastCalledWith({ itemGuid: 'ep', videoVolume: 0 })
  await view.findAll('.mix-row button')[1].trigger('click')
  expect(mocks.playbackExtras).toHaveBeenLastCalledWith({ itemGuid: 'ep', videoVolume: 0.65 })
  view.vm.mixer = !view.vm.mixer
  await view.vm.$nextTick()
  const target = view.get('.pip-target')
  const box = { left: 20, top: 25, width: 120, height: 68 }
  target.element.getBoundingClientRect = () => box
  Object.defineProperty(target.element, 'offsetParent', {
    value: { getBoundingClientRect: () => ({ left: 0, top: 0, width: 600, height: 300 }) },
  })
  expect(view.find('.video-controls [aria-label="playPage.pipSize"]').exists()).toBe(false)
  expect(view.find('.video-controls [aria-label="playPage.mediaOptions"]').exists()).toBe(true)
  target.element.setPointerCapture = vi.fn()
  const touch = { pointerId: 2, clientX: 40, clientY: 40 }
  await target.trigger('pointerdown', touch)
  await target.trigger('pointermove', { ...touch, clientX: 260 })
  expect(target.element.style.left).toBe('50%')
  expect(mocks.playbackExtras).toHaveBeenCalledWith({
    itemGuid: 'ep',
    bounds: {
      opacity: 1,
      x: 20 / innerWidth,
      y: 25 / innerHeight,
      width: 120 / innerWidth,
      height: 68 / innerHeight,
    },
  })
  await target.trigger('pointerup', touch)
  expect(view.emitted('frame')[0][0].x).toBe(0.5)
  view.vm.optionsOpen = true
  await flushPromises()
  const transparency = view.get('input[aria-label="playPage.pipTransparency"]')
  await transparency.setValue('65')
  expect(mocks.playbackExtras).toHaveBeenLastCalledWith({
    itemGuid: 'ep',
    bounds: expect.objectContaining({ opacity: 0.35 }),
  })
  await transparency.setValue('0')
  view.vm.optionsOpen = false
  await view.setProps({ frame: { x: 0.5, y: 0.1, size: 145 } })
  expect(target.element.style.getPropertyValue('--pip-size')).toBe('1.45')
  expect(target.element.style.left).toBe('50%')
  expect(view.find('.video-controls').exists()).toBe(true)
  await target.trigger('pointerdown', touch)
  await target.trigger('pointerup', touch)
  await target.trigger('pointerdown', touch)
  await target.trigger('pointerup', touch)
  expect(view.emitted('toggle-toolbar')).toBeUndefined()
  expect(player.setPaused).toHaveBeenLastCalledWith(true)
  await target.trigger('pointerdown', touch)
  await target.trigger('pointermove', { ...touch, clientX: 160 })
  expect(target.element.style.left).not.toBe('50%')
  await view.setProps({ locked: true })
  expect(target.element.style.left).toBe('50%')
  await target.trigger('pointerup', touch)
  await target.trigger('pointerdown', touch)
  await target.trigger('pointermove', { ...touch, clientX: 160 })
  expect(target.element.style.left).toBe('50%')
  await target.trigger('pointerup', touch)
  expect(view.emitted('frame')).toHaveLength(1)
  const edge = { ...touch, clientX: 130 }
  await target.trigger('pointerdown', edge)
  await target.trigger('pointermove', { ...edge, clientY: 60 })
  expect(view.get('.swipe-level').text()).toContain('45%')
  await target.trigger('pointerup', edge)
  expect(view.emitted('frame')).toHaveLength(1)
  await view.setProps({ locked: false })
  await target.trigger('pointerdown', touch)
  await target.trigger('pointerup', touch)
  await vi.waitFor(() => expect(view.emitted('toggle-toolbar')).toHaveLength(1))
  expect(view.find('.volume-handle').exists()).toBe(false)
  await view.vm.toggle()
  expect(view.find('.video-controls').exists()).toBe(true)
  expect(player.stop).not.toHaveBeenCalled()
  await player.onSeek(81, true)
  expect(mocks.startPlayback).toHaveBeenLastCalledWith(
    'ep',
    expect.objectContaining({ start_position: 81 }),
  )
  expect(player.open).toHaveBeenLastCalledWith(
    expect.objectContaining({ gameOverlay: true, startPaused: true, videoVolume: 0.45 }),
  )
  expect(view.get('[aria-label="player.previousEpisode"]').attributes('disabled')).toBeDefined()
  expect(mocks.startPlayback).toHaveBeenCalledTimes(2)
  await view.get('[aria-label="player.nextEpisode"]').trigger('click')
  await flushPromises()
  expect(mocks.startPlayback).toHaveBeenLastCalledWith(
    'second',
    expect.objectContaining({ start_position: 0 }),
  )
  await view.get('[aria-label="common.close"]').trigger('click')
  expect(view.emitted('game-volume').at(-1)).toEqual([0.45])
  expect(view.find('.volume-handle').exists()).toBe(false)
  localStorage.clear()
  expect(mocks.saveViewingHistory).toHaveBeenCalledWith(
    expect.objectContaining({ progress_seconds: 105 }),
  )
  expect(mocks.releaseStreamSession).toHaveBeenCalledWith('series-session', 'token')
  view.unmount()
  expect(player.stop).toHaveBeenCalledTimes(1)
})

it.each([false, true])('waits for CAM confirmation in game PiP (desktop=%s)', async (desktop) => {
  vi.clearAllMocks()
  mocks.getContinueWatching.mockResolvedValue([
    { episode_guid: 'cam-ep', progress_seconds: 42, show_title: 'Series' },
  ])
  const action = {
    status: 'confirm_quality',
    quality_warning: { kind: 'cam', source_id: 'cam-source', download: false },
  }
  player.start = vi.fn().mockResolvedValueOnce({ play_action: action }).mockResolvedValueOnce({})
  mocks.startPlayback
    .mockReset()
    .mockResolvedValueOnce(action)
    .mockResolvedValueOnce({ session_id: 'pip-id', token: 'tk' })
  player.setTrackProperty = vi.fn()
  player.state.value = { active: true, loaded: true, position: 42, duration: 200 }
  const view = mount(GameVideo, {
    props: { desktop },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true } },
  })
  try {
    await view.vm.action('picker')
    await view.get('.q-item').trigger('click')
    await flushPromises()
    expect(view.get('.video-preparation [role="alert"]').text()).toContain('playPage.camWarning')
    expect(player.open).not.toHaveBeenCalled()
    const request = desktop ? player.start : mocks.startPlayback
    expect(request).toHaveBeenCalledOnce()
    await view.vm.navigate('activate')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)
    if (desktop)
      expect(request).toHaveBeenLastCalledWith('cam-ep', 42, { confirmedQuality: 'cam-source' })
    else
      expect(request).toHaveBeenLastCalledWith(
        'cam-ep',
        expect.objectContaining({ confirmed_quality: 'cam-source' }),
      )
    expect(view.find('.video-preparation').exists()).toBe(false)
    expect(player.open).toHaveBeenCalledTimes(desktop ? 0 : 1)
  } finally {
    view.vm.close()
    view.unmount()
    mocks.startPlayback.mockReset()
  }
})

it('uses the shell for desktop PiP and routes game-window controls to the same episode', async () => {
  vi.clearAllMocks()
  mocks.getContinueWatching.mockResolvedValue([
    { episode_guid: 'first', progress_seconds: 91, show_title: 'Series' },
  ])
  player.start = vi.fn(async () => ({
    markers: [{ marker_type: 'intro', start: 100, end: 120 }],
  }))
  player.setTrackProperty = vi.fn()
  player.state.value = { active: true, position: 105, duration: 1000, loaded: true }
  const view = mount(GameVideo, {
    props: { desktop: true },
    global: { mocks: { $t: (key) => key }, stubs: { QIcon: true } },
  })
  await view.vm.action('picker')
  await view.get('.q-item').trigger('click')
  await flushPromises()
  expect(player.start).toHaveBeenCalledWith('first', 91)
  await player.releaseSession('pip-session', 'pip-token')
  expect(mocks.releaseStreamSession).toHaveBeenCalledWith('pip-session', 'pip-token')
  mocks.releaseStreamSession.mockClear()
  view.vm.optionsOpen = true
  await flushPromises()
  await view.get('input[aria-label="playPage.pipTransparency"]').setValue('65')
  expect(view.emitted('video-opacity').at(-1)).toEqual([0.35])
  expect(JSON.parse(localStorage.getItem('streamarr.desktop.game.v1')).pipTransparency).toBe(65)
  await view.setProps({ embedded: true, gameResolution: '5120x1440' })
  expect(view.get('.pip-options button[aria-pressed]').attributes('disabled')).toBeDefined()
  await view.setProps({ gameResolution: '2560x1440' })
  const split = view.get('.pip-options button[aria-pressed]')
  await split.trigger('click')
  expect(view.emitted('split').at(-1)).toEqual([true])
  expect(view.get('.pip-target').classes()).toContain('split')
  expect(view.emitted('video-opacity').at(-1)).toEqual([1])
  expect(view.find('input[aria-label="playPage.pipTransparency"]').exists()).toBe(false)
  await split.trigger('click')
  expect(view.emitted('split').at(-1)).toEqual([false])
  expect(view.emitted('video-opacity').at(-1)).toEqual([0.35])
  expect(player.start).toHaveBeenCalledTimes(1)
  await view.setProps({ embedded: false })
  view.vm.optionsOpen = false
  view.vm.mixer = true
  await flushPromises()
  const sliders = view.findAll('.mix-row input')
  await sliders[0].setValue('34')
  await sliders[1].setValue('61')
  expect(view.emitted('game-volume').at(-1)).toEqual([0.34])
  expect(player.setTrackProperty).toHaveBeenCalledWith('volume', 61)
  view.vm.duck = true
  await flushPromises()
  expect(player.setTrackProperty).toHaveBeenCalledWith('duckGame', true)
  player.state.value = { ...player.state.value, dialogue: true }
  await flushPromises()
  expect(view.emitted('game-volume').at(-1)[0]).toBeCloseTo(0.34 * 0.35)
  player.state.value = { ...player.state.value, dialogue: false }
  await flushPromises()
  expect(view.emitted('game-volume').at(-1)).toEqual([0.34])
  view.vm.duck = false
  await flushPromises()
  view.vm.mixer = false
  expect(player.setTrackProperty).toHaveBeenCalledWith('volume', expect.any(Number))
  expect(view.emitted('game-volume')).toBeTruthy()
  expect(mocks.startPlayback).not.toHaveBeenCalled()
  expect(player.open).not.toHaveBeenCalled()
  expect(view.find('.pip-target.desktop').exists()).toBe(true)
  await view.vm.action('skip')
  expect(player.seek).toHaveBeenCalledWith(120)
  await view.vm.action('rewind')
  expect(player.seek).toHaveBeenCalledWith(-10, true)
  await view.vm.action('pause')
  expect(player.setPaused).toHaveBeenCalledWith(true)
  await view.vm.action('mute')
  expect(player.setTrackProperty).toHaveBeenLastCalledWith('mute', true)
  await view.vm.action('size')
  expect(view.emitted('frame')[0][0].size).toBe(150)
  await view.setProps({ embedded: true })
  view.vm.optionsOpen = true
  await flushPromises()
  await view.get('.pip-options button[aria-pressed]').trigger('click')
  await view.vm.action('next')
  await flushPromises()
  expect(view.emitted('split').at(-1)).toEqual([true])
  expect(player.start).toHaveBeenLastCalledWith('second', 0)
  expect(player.stop).toHaveBeenCalledTimes(1)
  await view.vm.action('close')
  await flushPromises()
  expect(view.emitted('split').at(-1)).toEqual([false])
  expect(player.stop).toHaveBeenCalledTimes(2)
  expect(mocks.releaseStreamSession).not.toHaveBeenCalled()
  expect(mocks.playbackExtras).not.toHaveBeenCalled()
  view.unmount()
})

it('links the Android game mixer to media steps without applying the master twice', async () => {
  let update
  const remove = vi.fn()
  const mediaVolume = vi.fn(async ({ step = 15 }) => ({ step, max: 25, fixed: false }))
  const plugin = {
    mediaVolume,
    addListener: (name, fn) => {
      if (name === 'media:volume') update = fn
      return { remove }
    },
  }
  vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: plugin } })
  let view
  try {
    view = mount(GameVideo)
    await flushPromises()
    view.vm.mixer = !view.vm.mixer
    await view.vm.$nextTick()
    await flushPromises()
    expect(view.get('.mix-row output').text()).toBe('60%')
    await view.get('.mix-row input').setValue('10')
    await flushPromises()
    expect(mediaVolume).toHaveBeenLastCalledWith({ step: 10 })
    expect(view.get('.mix-row output').text()).toBe('40%')
    update({ step: 0, max: 25 })
    await flushPromises()
    expect(view.vm.volumeIcon).toBe('mdi-volume-off')
    expect(view.emitted('game-volume')).toEqual([[1]])
  } finally {
    view?.unmount()
    vi.unstubAllGlobals()
  }
  await flushPromises()
  expect(remove).toHaveBeenCalled()
})

vi.mock('src/features/library/mediaApi', () => ({
  getMediaItem: mocks.getMediaItem,
  getMediaSummary: mocks.getMediaItem,
  listMediaItems: async ({ media_type }) => ({
    items: [
      { guid: 'one', title: media_type, description: 'Artist', parent_guid: 'album' },
      { guid: 'two', title: 'Second' },
    ],
  }),
  getShowHierarchy: async () => ({
    seasons: [
      {
        season: { guid: 'season', sequence_number: 1 },
        episodes: [{ guid: 'ep1', title: 'Pilot', sequence_number: 1 }],
      },
    ],
  }),
}))
const audio = vi.hoisted(() => ({
  play: vi.fn((track) => {
    audio.currentTrack = track
  }),
  close: vi.fn(),
  setVolume: vi.fn((value) => {
    audio.volume = value
  }),
  seek: vi.fn(),
  next: vi.fn(),
  togglePlay: vi.fn(),
  hasNext: true,
  volume: 0.5,
}))
vi.mock('src/features/music/audioPlayer', () => ({ useAudioPlayerStore: () => audio }))

it.each(['MOVIES', 'SHOWS', 'SONGS'])(
  'selects %s without launching a second game',
  async (category) => {
    vi.clearAllMocks()
    mocks.getContinueWatching.mockResolvedValue([])
    mocks.startPlayback.mockResolvedValue({ session_id: 'session', token: 'token', duration: 600 })
    player.state.value = { active: true, loaded: true, position: 30, duration: 600 }
    const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
    await view.vm.openPicker()
    await view.get('[data-tab="' + category + '"]').trigger('click')
    await flushPromises()
    await view.get('.q-item').trigger('click')
    await flushPromises()
    if (category === 'MOVIES') expect(view.get('.now-playing').text()).toBe('MOVIES')
    if (category === 'SONGS') {
      expect(view.get('.now-playing strong').text()).toBe('Artist – SONGS')
      expect(view.get('.now-playing span').text()).toBe('Album')
      expect(audio.play).toHaveBeenCalledWith(
        expect.objectContaining({ guid: 'one' }),
        expect.arrayContaining([expect.objectContaining({ guid: 'two' })]),
      )
      expect(player.open).not.toHaveBeenCalled()
      await view.get('.play-video').trigger('click')
      expect(audio.togglePlay).toHaveBeenCalled()
      await view.get('[aria-label="playPage.nextSong"]').trigger('click')
      expect(audio.next).toHaveBeenCalled()
      view.unmount()
      expect(audio.close).toHaveBeenCalled()
      return
    }
    if (category === 'SHOWS') {
      expect(player.open).not.toHaveBeenCalled()
      expect(view.get('.q-item').text()).toContain('Pilot')
      await view.get('.q-item').trigger('click')
      await flushPromises()
      expect(view.get('.now-playing strong').text()).toBe('SHOWS')
      expect(view.get('.now-playing span').text()).toBe('S1 E1 · Pilot')
    }
    expect(player.open).toHaveBeenCalledWith(
      expect.objectContaining({
        gameOverlay: true,
        itemGuid: category === 'SHOWS' ? 'ep1' : 'one',
      }),
    )
    expect(view.find('[aria-label="player.nextEpisode"]').exists()).toBe(category === 'SHOWS')
    view.unmount()
    expect(mocks.saveViewingHistory).toHaveBeenCalledWith(
      expect.objectContaining({ content_type: category === 'SHOWS' ? 'episode' : 'movie' }),
    )
  },
)

it.each([
  ['EPISODES', 'episode', 93, false, 93],
  ['EPISODES', 'episode', 93, true, 0],
  ['MOVIES', 'movie', 595, false, 0],
  ['MOVIES', 'movie', 70, false, 70],
])(
  'remote PiP preserves %s history type %s at %i seconds (finished %s)',
  async (type, kind, progress, done, expected) => {
    vi.clearAllMocks()
    const media = { guid: 'chosen', media_type: type, title: 'Title' }
    const history = {
      media_item: media,
      progress_seconds: progress,
      duration_seconds: 600,
      is_completed: done,
      [kind + '_guid']: media.guid,
      ...(kind === 'episode' && { show_title: 'Series', season_number: 1, episode_number: 2 }),
    }
    const original = api.get
    const get = vi
      .spyOn(api, 'get')
      .mockImplementation(async (path) =>
        path === '/api/viewing-history' ? { data: { items: [history] } } : original(path),
      )
    mocks.startPlayback.mockResolvedValue({ session_id: 'session', token: 'token', duration: 600 })
    player.state.value = { active: true, loaded: true, position: 100, duration: 600 }
    const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
    try {
      await view.vm.remoteCommand({ action: 'play', item_guid: media.guid })
      await flushPromises()
      expect(get).toHaveBeenCalledWith(
        '/api/viewing-history',
        expect.objectContaining({
          params: expect.objectContaining({ content_guid: media.guid, per_page: 1 }),
        }),
      )
      expect(mocks.startPlayback).toHaveBeenCalledWith(
        media.guid,
        expect.objectContaining({
          start_position: expected,
        }),
      )
      expect(view.vm.snapshot()?.kind).toBe(kind)
      if (kind === 'episode') expect(view.vm.nowPlaying.title).toBe('Series')
      await view.vm.remoteCommand({ action: 'stop' })
      expect(mocks.saveViewingHistory).toHaveBeenCalledWith(
        expect.objectContaining({ content_type: kind, content_guid: media.guid }),
      )
    } finally {
      view.unmount()
      get.mockRestore()
    }
  },
)

it('starts a new remote episode with desktop episode controls and no movie ID', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ data: { items: [] } })
  mocks.getMediaItem.mockResolvedValueOnce({
    guid: 'pilot',
    media_type: 'EPISODES',
    title: 'Pilot',
  })
  player.start = vi.fn(async () => ({}))
  player.setTrackProperty = vi.fn()
  player.state.value = { active: true, loaded: true, position: 1, duration: 600 }
  const view = mount(GameVideo, {
    props: { desktop: true },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await view.vm.remoteCommand({ action: 'play', item_guid: 'pilot' })
    await flushPromises()
    expect(player.start).toHaveBeenCalledWith('pilot', 0)
    expect(view.vm.snapshot()?.kind).toBe('episode')
    expect(view.find('[aria-label="player.nextEpisode"]').exists()).toBe(true)
    await view.vm.remoteCommand({ action: 'next' })
    expect(player.start).toHaveBeenLastCalledWith('second', 0)
  } finally {
    view.unmount()
    get.mockRestore()
  }
})

it('a stop during a remote history lookup cancels the pending start', async () => {
  let resolve
  const get = vi.spyOn(api, 'get').mockReturnValueOnce(
    new Promise((done) => {
      resolve = done
    }),
  )
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  try {
    vi.clearAllMocks()
    const pending = view.vm.remoteCommand({ action: 'play', item_guid: 'late' })
    await view.vm.remoteCommand({ action: 'stop' })
    resolve({ data: { items: [] } })
    await pending
    expect(mocks.getMediaItem).not.toHaveBeenCalled()
    expect(mocks.startPlayback).not.toHaveBeenCalled()
    expect(view.vm.snapshot()).toBeNull()
  } finally {
    view.unmount()
    get.mockRestore()
  }
})

it('resolves show history to the playable episode and ignores game IDs in movie_guid', async () => {
  mocks.getContinueWatching.mockResolvedValue([
    { movie_guid: 'game', content_type: 'games' },
    { movie_guid: 'missing', content_type: 'shows' },
    {
      movie_guid: 'show',
      media_item: { media_type: 'SHOWS', title: 'Series' },
      progress_seconds: 1585,
    },
  ])
  mocks.getShowResume.mockRejectedValueOnce(new Error('Unavailable')).mockResolvedValueOnce({
    episode: { guid: 'resolved', title: 'Next episode' },
    season_number: 1,
    episode_number: 2,
    progress_seconds: 0,
  })
  mocks.startPlayback.mockResolvedValue({ session_id: 'resolved-session', token: 'video' })
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  await view.vm.openPicker()
  expect(view.findAll('.q-item')).toHaveLength(1)
  expect(view.text()).toContain('S1 E2')
  await view.get('.q-item').trigger('click')
  await flushPromises()
  expect(mocks.startPlayback).toHaveBeenLastCalledWith(
    'resolved',
    expect.objectContaining({ start_position: 0 }),
  )
  view.unmount()
})

it('navigates the media picker with the D-pad and plays the highlighted item with A', async () => {
  mocks.getContinueWatching.mockResolvedValue([
    { movie_guid: 'first', media_item: { title: 'First' } },
    { movie_guid: 'second', media_item: { title: 'Second' } },
  ])
  mocks.startPlayback.mockResolvedValue({ session_id: 'game-media', token: 'video' })
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  await view.vm.openPicker()
  await flushPromises()
  view.vm.navigate('down')
  view.vm.navigate('down')
  await flushPromises()
  expect(view.get('.highlighted').text()).toContain('Second')
  view.vm.navigate('activate')
  await flushPromises()
  expect(mocks.startPlayback).toHaveBeenLastCalledWith('second', expect.anything())
  view.unmount()
})

it('shows countdown, changes audio tracks, moves the video and remembers the episode for handoff', async () => {
  localStorage.clear()
  player.state.value = { active: true, loaded: true, position: 95, duration: 100 }
  mocks.startPlayback.mockResolvedValue({ session_id: 'ep', token: 'video' })
  mocks.getContinueWatching.mockResolvedValue([
    {
      episode_guid: 'first',
      show_guid: 'show',
      show_title: 'Series',
      season_number: 2,
      episode_number: 4,
    },
  ])
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  await view.vm.openPicker()
  await view.get('.q-item').trigger('click')
  await flushPromises()
  expect(view.get('.now-playing img').attributes('src')).toMatch(/^blob:/)
  expect(view.vm.snapshot()).toMatchObject({ kind: 'episode', season: 2, episode: 4, position: 95 })
  expect(view.vm.countdown).toBe(5)
  expect(view.find('button.pip-message').exists()).toBe(false)
  await view.get('[aria-label="playPage.mediaOptions"]').trigger('click')
  await flushPromises()
  await view
    .findAll('.pip-options button')
    .find((b) => b.text().includes('Deutsch'))
    .trigger('click')
  expect(player.selectAudioTrack).toHaveBeenCalledWith(2)
  view.vm.moveFrame('left')
  expect(view.emitted('frame').at(-1)[0].x).toBeLessThan(1)
  view.unmount()
})

it('restores a muted video and matches audio and subtitles by language on a different device', async () => {
  player.state.value = { loaded: true, position: 30, paused: true }
  mocks.startPlayback.mockResolvedValue({ session_id: 'other', token: 'token' })
  player.selectSubtitleTrack = vi.fn()
  const tracks = {
    audio: [{ id: 21, language: 'deu' }],
    selectedAudio: 3,
    subtitles: [{ id: 16, language: 'en-US' }],
    selectedSubtitle: null,
  }
  player.fetchTracks
    .mockResolvedValueOnce(tracks)
    .mockResolvedValueOnce({ ...tracks, selectedAudio: 21 })
    .mockResolvedValueOnce({ ...tracks, selectedAudio: 21, selectedSubtitle: 16 })
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  const before = localStorage.getItem('streamarr.desktop.game.v1')
  await view.vm.restore({
    kind: 'movie',
    guid: 'movie',
    position: 30,
    paused: true,
    game_volume: 25,
    video_volume: 0,
    audio_language: 'de',
    subtitle_language: 'en',
  })
  await flushPromises()
  expect(player.open).toHaveBeenLastCalledWith(
    expect.objectContaining({ videoVolume: 0, startPaused: true, startPosition: 30 }),
  )
  expect(player.selectAudioTrack).toHaveBeenLastCalledWith(21)
  expect(player.selectSubtitleTrack).toHaveBeenLastCalledWith(16)
  expect(view.vm.snapshot()).toMatchObject({
    game_volume: 25,
    video_volume: 0,
    audio_language: 'de',
    subtitle_language: 'en',
  })
  expect(localStorage.getItem('streamarr.desktop.game.v1')).toBe(before)
  view.unmount()
})

it('restores music at the shared level without replacing the local volume preference', async () => {
  audio.volume = 0.5
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  await view.vm.restore({
    kind: 'song',
    guid: 'song',
    position: 14,
    paused: false,
    music_volume: 0,
    game_volume: 36,
  })
  await flushPromises()
  expect(audio.setVolume).toHaveBeenCalledWith(0, false)
  expect(audio.seek).toHaveBeenCalledWith(14)
  expect(view.vm.snapshot()).toMatchObject({ music_volume: 0, game_volume: 36 })
  view.unmount()
  expect(audio.setVolume).toHaveBeenLastCalledWith(0.5, false)
})

it('advances PiP exactly once even with autoplay previously disabled', async () => {
  localStorage.setItem('streamarr.desktop.game.v1', JSON.stringify({ pipAutoNext: false }))
  mocks.getContinueWatching.mockResolvedValue([{ episode_guid: 'first', show_title: 'Series' }])
  player.start = vi.fn(async () => ({}))
  player.setTrackProperty = vi.fn()
  player.state.value = { active: true, loaded: true, position: 95, duration: 100 }
  const view = mount(GameVideo, {
    props: { desktop: true },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await view.vm.openPicker()
    await view.get('.q-item').trigger('click')
    await flushPromises()
    expect(view.vm.countdown).toBe(5)
    await view.get('[aria-label="playPage.mediaOptions"]').trigger('click')
    expect(view.get('.pip-options').text()).not.toContain('playPage.pipAuto')
    player.state.value = { ...player.state.value, ended: true, position: 100 }
    await flushPromises()
    expect(player.start.mock.calls).toEqual([
      ['first', 0],
      ['second', 0],
    ])
  } finally {
    view.unmount()
    localStorage.clear()
  }
})

it.each(['available', 'last', 'closed'])(
  'handles a delayed next episode response at PiP end (%s)',
  async (scenario) => {
    let resolve
    const next = new Promise((done) => {
      resolve = done
    })
    const get = api.get
    const request = vi
      .spyOn(api, 'get')
      .mockImplementation((path) => (path.endsWith('/first/episode-navigation') ? next : get(path)))
    mocks.getContinueWatching.mockResolvedValue([{ episode_guid: 'first', show_title: 'Series' }])
    player.start = vi.fn(async () => ({}))
    player.stop.mockClear()
    player.setTrackProperty = vi.fn()
    player.state.value = { active: true, loaded: true, position: 99, duration: 100 }
    const view = mount(GameVideo, {
      props: { desktop: true },
      global: { mocks: { $t: (key) => key } },
    })
    try {
      await view.vm.openPicker()
      await view.get('.q-item').trigger('click')
      await flushPromises()
      player.state.value = { ...player.state.value, ended: true, position: 100 }
      await flushPromises()
      expect(player.stop).not.toHaveBeenCalled()
      if (scenario === 'closed') view.vm.action('close')
      resolve({ data: { next_episode: scenario === 'last' ? null : { guid: 'second' } } })
      await flushPromises()
      expect(player.start.mock.calls.map(([id]) => id)).toEqual(
        scenario === 'available' ? ['first', 'second'] : ['first'],
      )
      expect(player.stop).toHaveBeenCalledTimes(1)
    } finally {
      view.unmount()
      request.mockRestore()
    }
  },
)

it('attaches to an own player through the game picker without starting another PiP', async () => {
  const device = { device_id: 'pc', name: 'Desktop', is_ws_connected: true }
  mocks.getContinueWatching.mockResolvedValue([])
  mocks.getMyDevices.mockResolvedValue([device])
  const get = vi.spyOn(api, 'get').mockResolvedValueOnce({
    data: {
      device,
      capabilities: { supported_commands: ['pause', 'seek'] },
      now_playing: {
        media_title: 'House',
        media_guid: 'ep',
        is_playing: true,
        duration_seconds: 900,
        position_seconds: 123,
      },
    },
  })
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  await view.vm.openPicker()
  await view.get('[data-tab="devices"]').trigger('click')
  await flushPromises()
  await view.findAll('.q-item')[1].trigger('click')
  await flushPromises()
  expect(view.get('.now-playing').text()).toContain('House')
  expect(view.get('.pip-progress input').element.value).toBe('123')
  expect(view.get('[aria-label="remoteControl.pauseCommand"]').element.disabled).toBe(false)
  await view.get('[aria-label="remoteControl.disconnect"]').trigger('click')
  expect(view.find('.now-playing').exists()).toBe(false)
  view.unmount()
  get.mockRestore()
})

it('resumes interrupted PiP at its last position without advancing the episode', async () => {
  mocks.getContinueWatching.mockResolvedValue([{ episode_guid: 'first', show_title: 'Series' }])
  player.start = vi.fn(async () => ({}))
  player.setTrackProperty = vi.fn()
  player.state.value = { active: true, loaded: true, position: 47, duration: 100 }
  const view = mount(GameVideo, {
    props: { desktop: true },
    global: { mocks: { $t: (key) => key } },
  })
  try {
    await view.vm.openPicker()
    await view.get('.q-item').trigger('click')
    await flushPromises()
    vi.useFakeTimers()
    player.state.value = {
      ...player.state.value,
      active: false,
      error: 'network',
      httpStatus: 503,
      ended: true,
    }
    await view.vm.$nextTick()
    await vi.advanceTimersByTimeAsync(1100)
    expect(player.start.mock.calls).toEqual([
      ['first', 0],
      ['first', 47],
    ])
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('discards a late audio selection error from a previous game companion episode', async () => {
  player.state.value = { active: true, loaded: true, position: 15, duration: 100 }
  mocks.startPlayback.mockResolvedValue({ session_id: 'series', token: 'video' })
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  const selected = Promise.withResolvers()
  player.selectAudioTrack.mockReturnValueOnce(selected.promise)
  try {
    await view.vm.restore({ kind: 'episode', guid: 'first', position: 15 })
    await flushPromises()
    await view.get('[aria-label="playPage.mediaOptions"]').trigger('click')
    await flushPromises()
    await view
      .findAll('.pip-options button')
      .find((b) => b.text().includes('Deutsch'))
      .trigger('click')
    view.vm.close()
    await flushPromises()
    await view.vm.restore({ kind: 'episode', guid: 'second', position: 15 })
    await flushPromises()
    await view.get('[aria-label="playPage.mediaOptions"]').trigger('click')
    await flushPromises()
    selected.reject(new Error('first episode closed'))
    await flushPromises()
    expect(view.vm.snapshot().guid).toBe('second')
    expect(view.get('.pip-options').text()).not.toContain('playPage.gameVideoError')
  } finally {
    view.unmount()
  }
})

it('cannot end a new companion stream while an old episode change is pausing', async () => {
  player.state.value = { active: true, loaded: true, position: 15, duration: 100 }
  mocks.startPlayback
    .mockResolvedValueOnce({ session_id: 'before', token: 'first' })
    .mockResolvedValueOnce({ session_id: 'after', token: 'new' })
  mocks.releaseStreamSession.mockClear()
  const view = mount(GameVideo, { global: { mocks: { $t: (key) => key } } })
  try {
    await view.vm.restore({ kind: 'episode', guid: 'first', position: 15 })
    await flushPromises()
    const paused = Promise.withResolvers()
    player.setPaused.mockClear().mockReturnValueOnce(paused.promise)
    const changing = view.vm.action('next')
    expect(player.setPaused).toHaveBeenCalledWith(true)
    view.vm.close()
    await view.vm.restore({ kind: 'episode', guid: 'other', position: 12 })
    paused.resolve()
    await changing
    expect(mocks.releaseStreamSession).toHaveBeenCalledExactlyOnceWith('before', 'first')
    expect(view.vm.snapshot().guid).toBe('other')
  } finally {
    view.unmount()
  }
})
