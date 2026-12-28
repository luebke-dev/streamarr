import { mount, flushPromises } from '@vue/test-utils'
import { reactive, ref } from 'vue'
import { QBtn, QCardSection, QItem, QItemLabel, QItemSection, QList, QSelect } from 'quasar'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import ContinueWatching from 'src/features/library/home/ContinueWatching.vue'

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  remove: vi.fn(),
  push: vi.fn(),
  music: vi.fn(),
  audio: { close: vi.fn() },
  clearRemote: vi.fn(),
}))
vi.mock('src/features/music/audioPlayer', () => ({ useAudioPlayerStore: () => mocks.audio }))
vi.mock('src/features/remote-control/remoteControl', () => ({
  useRemoteControlStore: () => ({ clearTargetDevice: mocks.clearRemote }),
}))
const fields = ref()
vi.mock('src/features/library/artwork/usePosterBadges', () => ({ usePosterBadges: () => fields }))
vi.mock('src/shared/api/client', () => ({
  api: { get: mocks.get, post: mocks.post, delete: mocks.remove },
}))
vi.mock('src/features/music/musicPlayback', () => ({ playLibraryMusic: mocks.music }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mocks.push }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
const ws = {
  currentPlayback: reactive({ value: {} }),
  onGlobalEvent: vi.fn(),
  offGlobalEvent: vi.fn(),
  onReconnected: vi.fn(),
  offReconnected: vi.fn(),
}
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => ws }))
const auth = reactive({ user: { guid: 'me' } })
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
const active = {
  session_id: 'running',
  media_id: 'game',
  title: 'RDR',
  preview: 'YWJj',
  devices: 1,
  context: { resolution: '2404x1080', fps: 60, ping: 23, loss: 0.4 },
}
let wrapper
function show(props = {}) {
  wrapper = mount(ContinueWatching, {
    props,
    global: {
      mocks: { $t: (key) => key },
      components: { QBtn, QCardSection, QItem, QItemLabel, QItemSection, QList, QSelect },
      stubs: {
        QDialog: { name: 'QDialog', template: '<div><slot /></div>' },
        QCard: { template: '<div><slot /></div>' },
        QImg: { template: '<div class="picture"><slot /></div>' },
        QIcon: true,
        QLinearProgress: true,
      },
    },
  })
  return flushPromises()
}

beforeEach(() => {
  vi.useFakeTimers()
  ws.currentPlayback.value = {}
  fields.value = {
    show_progress: true,
    show_year: true,
    live_preview: true,
    show_parking: true,
    show_play_time: true,
  }
  mocks.post.mockReset().mockResolvedValue({})
  mocks.remove.mockReset().mockResolvedValue({})
  ws.onGlobalEvent.mockClear()
  auth.user = { guid: 'me' }
  mocks.push.mockReset()
  mocks.music.mockReset()
  mocks.audio.close.mockReset()
  mocks.clearRemote.mockReset()
  mocks.audio.expanded = false
  mocks.get.mockReset().mockImplementation(async (path) => ({
    data: path.endsWith('sessions')
      ? [active]
      : [
          {
            guid: 'movie',
            content_type: 'movie',
            progress_percentage: 52,
            media_item: { guid: 'movie', title: 'Movie' },
          },
          { guid: 'history', content_type: 'game', media_item: { guid: 'game', title: 'RDR' } },
        ],
  }))
})
afterEach(() => {
  wrapper.unmount()
  vi.useRealTimers()
})

it('plays an unstarted follow-up directly and shows no empty progress track', async () => {
  mocks.get.mockResolvedValueOnce({
    data: [
      {
        guid: 'episode',
        episode_guid: 'episode',
        content_type: 'episode',
        show_title: 'Test Series',
        season_number: 2,
        episode_number: 1,
        progress_percentage: 0,
        media_item: { guid: 'episode', title: 'The Return', parent_guid: 'season' },
      },
    ],
  })
  await show({ contentType: 'episode' })
  const card = wrapper.get('[data-continue-id="episode"]')
  expect(card.text()).toContain('Test Series')
  expect(card.text()).toContain('The Return')
  expect(card.find('q-linear-progress-stub').exists()).toBe(false)
  await card.get('.preview').trigger('tv-play')
  expect(mocks.push).toHaveBeenCalledWith({ path: '/play/episode', query: { type: 'episode' } })
})

it('hides an empty series row after the finale', async () => {
  mocks.get.mockResolvedValueOnce({ data: [] })
  await show({ contentType: 'episode' })
  expect(wrapper.find('.continue-watching-section').exists()).toBe(false)
})

it('keeps the pulse on parked games and resumes the same session', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, devices: 0, parked: true }] : [],
  }))
  await show()
  const card = wrapper.get('.live-frame')
  expect(card.get('.parked-game').text()).toBe('')
  expect(card.get('.parked-game').attributes('aria-label')).toBe('common.parked')
  expect(card.attributes('aria-label')).toContain('common.parked')
  await card.get('.preview').trigger('click')
  await flushPromises()
  expect(mocks.push).toHaveBeenCalledWith({
    path: '/play/game',
    query: { type: 'game', session: 'running', mode: 'join' },
  })
})

it('does not label a party with only guest connections as parked', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, devices: 0, parked: false }] : [],
  }))
  await show()
  expect(wrapper.get('.live-frame').attributes('aria-label')).toContain('viewingHistory.liveGame')
  expect(wrapper.find('.parked-game').exists()).toBe(false)
})

it('promotes a live preview and offers join, takeover or stop before TV play', async () => {
  await show()
  const cards = wrapper.findAll('[data-continue-id]')
  expect(cards).toHaveLength(2)
  expect(cards[0].classes()).toContain('live-frame')
  expect(cards[1].classes()).not.toContain('live-frame')
  expect(cards[0].attributes('aria-label')).toContain('viewingHistory.liveGame')
  expect(cards[0].text()).not.toContain('viewingHistory.liveGame')
  expect(cards[0].get('.poster-caption').text()).toBe('RDR')
  expect(cards[0].find('.picture .poster-caption').exists()).toBe(false)
  expect(cards[0].find('q-linear-progress-stub').exists()).toBe(false)
  expect(cards[1].find('q-linear-progress-stub').exists()).toBe(true)
  expect(cards[0].text()).not.toMatch(/2404x1080|60 FPS|23 ms|0\.4%|packetLoss/)
  expect(cards[0].find('.picture').attributes('src')).toBe('data:image/jpeg;base64,YWJj')
  await cards[0].get('.poster-caption').trigger('click')
  expect(mocks.push).toHaveBeenCalledExactlyOnceWith('/media/game')
  mocks.push.mockClear()
  await cards[0].get('.preview').trigger('tv-play')
  expect(mocks.push).not.toHaveBeenCalled()
  expect(wrapper.findAll('[data-action]').map((row) => row.attributes('data-action'))).toEqual([
    'takeover',
    'join',
    'stop',
  ])
  await wrapper.get('[data-action="join"]').trigger('click')
  await flushPromises()
  expect(mocks.push).toHaveBeenCalledExactlyOnceWith({
    path: '/play/game',
    query: { type: 'game', session: 'running', mode: 'join' },
  })
  expect(mocks.post).not.toHaveBeenCalled()
  mocks.get.mockResolvedValueOnce({ data: [] })
  await vi.advanceTimersByTimeAsync(15000)
  expect(wrapper.find('.live-frame').exists()).toBe(false)
  expect(wrapper.findAll('[data-continue-id]')).toHaveLength(2)
})

it('offers stop even when both device slots are occupied', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, devices: 2 }] : [],
  }))
  await show()
  expect(wrapper.get('.continue-watching-card').text()).toContain('viewingHistory.twoDevices')
  const card = wrapper.get('[data-continue-id]')
  await card.get('.preview').trigger('click')
  expect(wrapper.get('[data-action="join"]').classes()).toContain('disabled')
  expect(wrapper.get('[data-action="takeover"]').classes()).toContain('disabled')
  expect(wrapper.get('[data-action="stop"]').classes()).not.toContain('disabled')
  expect(mocks.push).not.toHaveBeenCalled()
  expect(wrapper.find('q-linear-progress-stub').exists()).toBe(false)
})

it('never loads previews in movie rows', async () => {
  await show({ contentType: 'movie' })
  expect(mocks.get).toHaveBeenCalledWith('/api/coordinator/sessions', {
    params: { previews: false },
  })
  expect(wrapper.find('[data-continue-id="live-running"]').exists()).toBe(false)
  expect(wrapper.find('.live-frame').exists()).toBe(false)
})

it('discards an old account response arriving after sign-out', async () => {
  let finish
  mocks.get.mockImplementation((path) =>
    path.endsWith('sessions')
      ? new Promise((resolve) => {
          finish = resolve
        })
      : Promise.resolve({ data: [] }),
  )
  await show({ contentType: 'game' })
  auth.user = null
  await flushPromises()
  finish({ data: [active] })
  await flushPromises()
  expect(wrapper.find('.live-frame').exists()).toBe(false)
})

it('refreshes the live frame after the server cache expires and stops on unmount', async () => {
  await show()
  const changed = { ...active, preview: 'bmV3' }
  mocks.get.mockResolvedValueOnce({ data: [changed] })
  await vi.advanceTimersByTimeAsync(8499)
  expect(wrapper.get('.picture').attributes('src')).toBe('data:image/jpeg;base64,YWJj')
  await vi.advanceTimersByTimeAsync(1)
  expect(wrapper.get('.picture').attributes('src')).toBe('data:image/jpeg;base64,bmV3')
  wrapper.unmount()
  mocks.get.mockClear()
  await vi.advanceTimersByTimeAsync(30000)
  expect(mocks.get).not.toHaveBeenCalled()
})

it('tracks active devices independently and opens movie details from the title', async () => {
  await show({ contentType: 'movie' })
  const update = ws.onGlobalEvent.mock.calls[0][1]
  const movie = wrapper.get('[data-continue-id="movie"]')
  const event = { device_id: 'tv', media_guid: 'movie', is_playing: true }
  update(event)
  update({ ...event, device_id: 'pc' })
  update({ ...event, is_playing: false })
  await flushPromises()
  expect(movie.classes()).toContain('live-frame')
  await movie.get('.poster-caption').trigger('click')
  expect(mocks.push).toHaveBeenCalledWith('/media/movie')
  update({ ...event, device_id: 'pc', media_guid: null })
  await flushPromises()
  expect(movie.classes()).not.toContain('live-frame')
  update(event)
  await vi.advanceTimersByTimeAsync(15001)
  expect(movie.classes()).not.toContain('live-frame')
})

it.each(['music', 'episode', 'book'])(
  'uses the media ID for local %s playback',
  async (content_type) => {
    mocks.get.mockResolvedValueOnce({
      data: [{ guid: 'row', content_type, media_item: { guid: 'id' } }],
    })
    await show({ contentType: content_type })
    ws.currentPlayback.value = { mediaGuid: 'id', isPlaying: true }
    await flushPromises()
    expect(wrapper.find('.live-frame').exists()).toBe(true)
    ws.currentPlayback.value.isPlaying = false
    await flushPromises()
    expect(wrapper.find('.live-frame').exists()).toBe(false)
  },
)

it('marks a connected player on load and ignores an older event after pause', async () => {
  const now = new Date().toISOString()
  const device = {
    device_id: 'tv',
    user_id: 'me',
    is_ws_connected: true,
    is_playing: true,
    playback_updated_at: now,
    current_media_guid: 'movie',
  }
  mocks.get
    .mockResolvedValueOnce({
      data: [
        { guid: 'row', content_type: 'movie', movie_guid: 'movie' },
        { guid: 'other', content_type: 'movie', movie_guid: 'other' },
      ],
    })
    .mockResolvedValueOnce({
      data: {
        items: [
          device,
          { ...device, device_id: 'offline', current_media_guid: 'other', is_ws_connected: false },
        ],
      },
    })
  await show({ contentType: 'movie' })
  expect(wrapper.get('.live-frame').attributes('data-continue-id')).toBe('row')
  expect(wrapper.findAll('.live-frame')).toHaveLength(1)
  const update = ws.onGlobalEvent.mock.calls[0][1]
  update({
    device_id: 'tv',
    is_playing: false,
    updated_at: new Date(Date.now() + 1000).toISOString(),
  })
  update({ device_id: 'tv', media_guid: 'movie', is_playing: true, updated_at: now })
  await flushPromises()
  expect(wrapper.find('.live-frame').exists()).toBe(false)
  wrapper.unmount()
  expect(ws.offGlobalEvent).toHaveBeenCalledWith('device_playback', update)
})

it('discovers a remote episode even when the initial resume list is empty', async () => {
  let saved = []
  const episode = { guid: 'entry', content_type: 'episode', episode_guid: 'ep', show_guid: 'show' }
  const history = vi.fn(() => ({ data: saved }))
  const lookup = vi.fn(() => ({ data: { items: [episode] } }))
  mocks.get.mockImplementation(async (path, { params }) => {
    if (path.endsWith('continue-watching')) return history()
    if (path.endsWith('viewing-history')) return lookup(params)
    if (path.endsWith('sessions')) return { data: [] }
    return { data: { items: [] } }
  })
  await show()
  expect(wrapper.find('[data-continue-id]').exists()).toBe(false)
  const update = ws.onGlobalEvent.mock.calls[0][1]
  const event = { device_id: 'pc', media_guid: 'ep', media_type: 'episode', is_playing: true }
  update(event)
  await flushPromises()
  expect(wrapper.get('[data-continue-id="entry"]').classes()).toContain('live-frame')
  expect(lookup).toHaveBeenCalledWith({ content_guid: 'ep', current_only: true, per_page: 1 })
  update({ ...event, position_seconds: 45 })
  await flushPromises()
  expect(lookup).toHaveBeenCalledTimes(1)
  expect(history).toHaveBeenCalledTimes(1)
  saved = [episode]
  update({ ...event, is_playing: false })
  await flushPromises()
  expect(history).toHaveBeenCalledTimes(2)
  expect(wrapper.get('[data-continue-id="entry"]').classes()).not.toContain('live-frame')
})

it('reloads history on return and reconnect, keeping series out of movie rows', async () => {
  let saved = []
  const history = vi.fn(() => ({ data: saved }))
  mocks.get.mockImplementation(async (path) => {
    if (path.endsWith('continue-watching')) return history()
    return { data: path.endsWith('sessions') ? [] : { items: [] } }
  })
  await show({ contentType: 'movie' })
  const update = ws.onGlobalEvent.mock.calls[0][1]
  update({ device_id: 'pc', media_guid: 'ep', media_type: 'episode', is_playing: true })
  await flushPromises()
  expect(mocks.get.mock.calls.some(([path]) => path.endsWith('viewing-history'))).toBe(false)
  saved = [{ guid: 'resumed', content_type: 'movie', movie_guid: 'movie' }]
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(wrapper.find('[data-continue-id="resumed"]').exists()).toBe(true)
  saved = []
  ws.onReconnected.mock.lastCall[0]()
  await flushPromises()
  expect(history).toHaveBeenCalledTimes(3)
  expect(wrapper.find('[data-continue-id="resumed"]').exists()).toBe(false)
})

it('requests a preview ticket and keeps the snapshot under the live canvas', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, preview_ticket: 'card-only' }] : [],
  }))
  await show()
  expect(mocks.get).toHaveBeenCalledWith('/api/coordinator/sessions', {
    params: { previews: true, live_preview: true },
  })
  const picture = wrapper.get('.picture')
  expect(wrapper.get('.preview-artwork canvas').attributes('aria-hidden')).toBe('true')
  expect(picture.attributes('src')).toBe('data:image/jpeg;base64,YWJj')
  expect(wrapper.html()).not.toContain('card-only')
})

it.each([null, 'episode'])(
  'pulses the companion episode independently of the game in %s rows',
  async (contentType) => {
    const media = { guid: 'sgu', kind: 'episode', paused: false, parked: false }
    const session = { ...active, context: { media, media_age_seconds: 1 } }
    mocks.get.mockImplementation(async (path) => ({
      data: path.endsWith('sessions')
        ? [session]
        : path.includes('devices')
          ? { items: [] }
          : [
              {
                guid: 'history-row',
                episode_guid: 'sgu',
                content_type: 'episode',
                media_item: { guid: 'show', title: 'Stargate Universe' },
              },
              {
                guid: 'other-row',
                episode_guid: 'other',
                content_type: 'episode',
                media_item: { guid: 'show' },
              },
            ],
    }))
    await show({ contentType })
    const frames = () =>
      wrapper.findAll('.live-frame').map((card) => card.attributes('data-continue-id'))
    const games = contentType ? [] : ['live-running']
    expect(frames()).toEqual([...games, 'history-row'])
    media.paused = true
    await vi.advanceTimersByTimeAsync(8500)
    expect(frames()).toEqual(games)
    media.paused = false
    media.guid = 'other'
    await vi.advanceTimersByTimeAsync(8500)
    expect(frames()).toEqual([...games, 'other-row'])
    media.parked = true
    await vi.advanceTimersByTimeAsync(8500)
    expect(frames()).toEqual(games)
    media.parked = false
    session.context.media_age_seconds = 14
    await vi.advanceTimersByTimeAsync(8500)
    expect(frames()).toEqual(games)
  },
)

it.each([true, false])(
  'pairs the actual completed PiP episode even with earlier history %s',
  async (previous) => {
    const media = { guid: 'new', kind: 'episode', paused: false, position: 2460 }
    const context = { media, media_age_seconds: 1 }
    const episode = (id) => ({
      guid: id + '-card',
      episode_guid: id,
      show_guid: 'show',
      content_type: 'episode',
      media_item: { guid: id, title: id },
      duration_seconds: 2610,
    })
    let lookups = 0
    mocks.get.mockImplementation(async (path, config) => {
      if (path.endsWith('sessions')) return { data: [{ ...active, context }] }
      if (path.includes('devices')) return { data: { items: [] } }
      if (path.endsWith('continue-watching')) return { data: previous ? [episode('old')] : [] }
      expect(path).toBe('/api/viewing-history')
      expect(config.params.content_guid).toBe('new')
      lookups++
      return { data: { items: [{ ...episode('new'), is_completed: true }] } }
    })
    await show()
    expect(wrapper.findAll('.session-pair .live-frame')).toHaveLength(2)
    expect(wrapper.find('[data-continue-id="old-card"]').exists()).toBe(false)
    const current = wrapper.get('[data-continue-id="new-card"]')
    expect(Number(current.get('q-linear-progress-stub').attributes('value'))).toBeCloseTo(
      2460 / 2610,
    )
    await current.get('.preview').trigger('tv-play')
    expect(wrapper.find('[data-action="takeover"]').exists()).toBe(true)
    expect(wrapper.find('[data-action="join"]').exists()).toBe(false)
    expect(mocks.push).not.toHaveBeenCalled()
    context.media_age_seconds = 10
    await vi.advanceTimersByTimeAsync(8500)
    expect(lookups).toBe(1)
    await vi.advanceTimersByTimeAsync(2001)
    expect(wrapper.find('.session-pair').exists()).toBe(false)
    expect(wrapper.find('[data-continue-id="new-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-continue-id="old-card"]').exists()).toBe(previous)
  },
)

it('fetches a missing PiP episode once on a live change, then expires it without a fresh report', async () => {
  let lookups = 0
  let context = {}
  mocks.get.mockImplementation(async (path) => {
    if (path.endsWith('sessions')) return { data: [{ ...active, context }] }
    if (path.includes('devices')) return { data: { items: [] } }
    lookups++
    const items = [
      {
        guid: 'card',
        episode_guid: lookups === 1 ? 'old' : 'new',
        content_type: 'episode',
        media_item: { title: 'Series' },
      },
    ]
    return { data: path.endsWith('continue-watching') ? items : { items } }
  })
  await show()
  expect(wrapper.findAll('.live-frame')).toHaveLength(1)
  context = { media: { guid: 'new', kind: 'episode', paused: false }, media_age_seconds: 10 }
  await vi.advanceTimersByTimeAsync(8500)
  expect(wrapper.findAll('.live-frame')).toHaveLength(2)
  expect(lookups).toBe(2)
  await vi.advanceTimersByTimeAsync(2001)
  expect(wrapper.findAll('.live-frame')).toHaveLength(1)
})

it('links only the matching PiP card and keeps both actions and the rest of the history intact', async () => {
  const companion = { guid: 'sgu', position: 1125, kind: 'episode', paused: false, parked: false }
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions')
      ? [
          { ...active, context: { media: companion, media_age_seconds: 1 } },
          { ...active, session_id: 'other', media_id: 'other-game' },
        ]
      : path.includes('devices')
        ? { items: [] }
        : [
            { guid: 'unrelated', content_type: 'movie', movie_guid: 'movie' },
            {
              guid: 'series-row',
              content_type: 'episode',
              episode_guid: 'sgu',
              media_item: { guid: 'sgu', parent_guid: 'series', title: 'Universe' },
            },
          ],
  }))
  await show()
  const pair = wrapper.get('.session-pair')
  expect(pair.getComponent({ name: 'LiveMediaPreview' }).props('path')).toBe(
    '/api/devices/game/running/scene/sgu?cell=112',
  )
  expect(pair.attributes('role')).toBe('group')
  expect(pair.get('.session-link').attributes('aria-hidden')).toBe('true')
  const ids = () =>
    wrapper.findAll('[data-continue-id]').map((el) => el.attributes('data-continue-id'))
  expect(ids()).toEqual(['live-running', 'series-row', 'live-other', 'unrelated'])
  expect(pair.findAll('.continue-watching-card')).toHaveLength(2)
  await pair.get('[data-continue-id="live-running"] .poster-caption').trigger('click')
  expect(mocks.push.mock.calls[0][0]).toBe('/media/game')
  await pair.get('[data-continue-id="series-row"] .poster-caption').trigger('click')
  expect(mocks.push).toHaveBeenLastCalledWith('/media/series')
  companion.paused = true
  await vi.advanceTimersByTimeAsync(8500)
  expect(wrapper.find('.session-pair').exists()).toBe(false)
  expect(ids()).toEqual(['live-running', 'live-other', 'unrelated', 'series-row'])
})

it('loads only visible movie scenes, follows seeks and restores the artwork on pause', async () => {
  let intersect
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(cb) {
        intersect = (isIntersecting) => cb([{ isIntersecting }])
      }
      observe() {}
      disconnect() {}
    },
  )
  const original = URL.createObjectURL
  const revoke = URL.revokeObjectURL
  URL.createObjectURL = vi.fn(() => 'blob:scene')
  URL.revokeObjectURL = vi.fn()
  try {
    await show({ contentType: 'movie' })
    const update = ws.onGlobalEvent.mock.calls.find(([key]) => key === 'device_playback')[1]
    const play = async (position_seconds, is_playing = true) => {
      update({ device_id: 'pc', media_guid: 'movie', position_seconds, is_playing })
      await flushPromises()
    }
    const scenes = () =>
      mocks.get.mock.calls.map(([path]) => path).filter((path) => path.includes('/scene/'))
    mocks.get.mockResolvedValue({ data: new Blob(['frame'], { type: 'image/jpeg' }) })
    await play(32)
    expect(scenes()).toEqual([])
    intersect(true)
    await flushPromises()
    expect(wrapper.get('img').attributes('src')).toBe('blob:scene')
    await play(39)
    expect(scenes()).toEqual(['/api/devices/by-id/pc/scene/movie?cell=3'])
    mocks.get.mockResolvedValue({ data: null })
    await play(5)
    expect(scenes()[1]).toContain('?cell=0')
    expect(wrapper.find('img').exists()).toBe(false)
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:scene')
    intersect(false)
    await play(40)
    expect(scenes()).toHaveLength(2)
    await play(40, false)
    expect(wrapper.findComponent({ name: 'LiveMediaPreview' }).exists()).toBe(false)
  } finally {
    URL.createObjectURL = original
    URL.revokeObjectURL = revoke
    vi.unstubAllGlobals()
  }
})

it('uses poster captions below the paired previews, including game and episode years', async () => {
  const media = { guid: 'episode', kind: 'episode', position: 42 }
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions')
      ? [{ ...active, year: 2018, context: { media, media_age_seconds: 1 } }]
      : path.includes('devices')
        ? { items: [] }
        : [
            {
              guid: 'row',
              episode_guid: media.guid,
              content_type: 'episode',
              show_title: 'Universe',
              duration_seconds: 420,
              season_number: 1,
              episode_number: 4,
              media_item: { guid: media.guid, title: 'Darkness', release_date: '2009-10-16' },
            },
          ],
  }))
  await show()
  const pair = wrapper.get('.session-pair')
  const captions = pair.findAll('.preview + .poster-caption')
  expect(captions.map((c) => c.get('strong').text())).toEqual([
    'RDR',
    'Universe - S01E04: Darkness',
  ])
  expect(captions.map((c) => c.get('.ellipsis').text())).toEqual(['2018', '2009'])
  expect(pair.findAll('.preview q-linear-progress-stub')).toHaveLength(1)
  expect(pair.get('.preview .session-link').exists()).toBe(true)
})

it.each(['music', 'song', 'songs'])(
  'opens the %s album from its title and resumes the saved song on the cover',
  async (content_type) => {
    const song = {
      guid: 'row',
      song_guid: 'song',
      content_type,
      progress_seconds: 85,
      media_item: {
        guid: 'song',
        title: 'Track',
        poster_path: '/api/song.jpg',
        extra_data: '{"album_artist":"Artist"}',
      },
      music_context: {
        guid: 'album',
        title: 'Album',
        media_type: 'ALBUMS',
        poster_path: '/api/album.jpg',
        release_date: '1993-11-09',
      },
    }
    mocks.get.mockImplementation(async (path) => ({
      data: path.includes('devices') ? { items: [] } : path.endsWith('sessions') ? [] : [song],
    }))
    await show({ contentType: 'music' })
    const card = wrapper.get('.music-card')
    expect(card.get('.picture').attributes('ratio')).toBe('1')
    expect(card.getComponent({ name: 'ArtworkImage' }).props('src')).toBe('/api/album.jpg')
    expect(card.get('.poster-caption strong').text()).toBe('Album')
    expect(card.get('.poster-caption .ellipsis').text()).toBe('1993 · Artist')
    await card.get('.poster-caption').trigger('click')
    expect(mocks.push).toHaveBeenCalledWith('/media/album')
    expect(mocks.music).not.toHaveBeenCalled()
    expect(card.get('.preview').attributes('aria-label')).toContain('Track')
    await card.get('.preview').trigger('click')
    await flushPromises()
    expect(mocks.music).toHaveBeenCalledWith({ guid: 'song' }, { resumeAt: 85 })
    expect(mocks.push).toHaveBeenCalledTimes(1)
  },
)

it('opens an artist for an albumless track and keeps the TV play shortcut', async () => {
  const song = {
    guid: 'row',
    content_type: 'songs',
    progress_seconds: 42,
    media_item: { guid: 'song', parent_guid: 'placeholder', title: 'Track' },
    music_context: { guid: 'artist', title: 'Artist', media_type: 'ARTISTS' },
  }
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [] : [song],
  }))
  await show()
  const card = wrapper.get('.music-card .continue-watching-card')
  expect(card.get('.poster-caption strong').text()).toBe('Artist')
  await card.get('.poster-caption').trigger('keydown.enter')
  expect(mocks.push).toHaveBeenCalledWith('/media/artist')
  expect(mocks.music).not.toHaveBeenCalled()
  await card.get('.preview').trigger('tv-play')
  await flushPromises()
  expect(mocks.music).toHaveBeenCalledWith({ guid: 'song' }, { resumeAt: 42 })
})

it('pairs the playing song with the game once and restores the album card afterwards', async () => {
  const media = { guid: 'new', kind: 'song', paused: false, position: 56 }
  const context = { media, media_age_seconds: 1 }
  const track = (guid) => ({
    guid: guid + '-row',
    content_type: 'songs',
    duration_seconds: 120,
    media_item: { guid, title: guid, parent_guid: 'album' },
  })
  const card = {
    ...track('old'),
    music_context: { guid: 'album', title: 'Album', media_type: 'ALBUMS' },
  }
  mocks.get.mockImplementation(async (path) => {
    if (path.endsWith('sessions')) return { data: [{ ...active, context }] }
    if (path.includes('devices')) return { data: { items: [] } }
    if (path.endsWith('continue-watching')) return { data: [card] }
    return { data: { items: [track('new')] } }
  })
  await show()
  const playing = wrapper.get('.session-pair [data-continue-id="new-row"]')
  expect(playing.get('.poster-caption strong').text()).toBe('Album')
  expect(wrapper.find('[data-continue-id="old-row"]').exists()).toBe(false)
  await playing.get('.preview').trigger('click')
  expect(wrapper.find('[data-action="takeover"]').exists()).toBe(true)
  expect(wrapper.find('[data-action="join"]').exists()).toBe(false)
  expect(mocks.music).not.toHaveBeenCalled()
  media.paused = true
  await vi.advanceTimersByTimeAsync(8500)
  expect(wrapper.find('.session-pair').exists()).toBe(false)
  expect(wrapper.get('.music-card [data-continue-id="old-row"]').exists()).toBe(true)
})

it.each(['movie', 'book', 'game'])(
  'plays an inactive %s from the artwork, and opens details only from the title',
  async (type) => {
    const item = { guid: 'row', content_type: type, media_item: { guid: 'id', title: 'Title' } }
    mocks.get.mockImplementation(async (path) => ({
      data: path.endsWith('continue-watching') ? [item] : [],
    }))
    await show({ contentType: type })
    await wrapper.get('.preview').trigger('click')
    await flushPromises()
    expect(mocks.push).toHaveBeenCalledExactlyOnceWith({ path: '/play/id', query: { type } })
    expect(wrapper.find('.stream-choice').exists()).toBe(false)
    await wrapper.get('.poster-caption').trigger('click')
    expect(mocks.push).toHaveBeenLastCalledWith('/media/id')
    expect(mocks.push).toHaveBeenCalledTimes(2)
  },
)

it('offers a takeover of exactly the selected game without creating another session', async () => {
  await show()
  await wrapper.get('.live-frame .preview').trigger('click')
  expect(mocks.push).not.toHaveBeenCalled()
  await wrapper.get('[data-action="takeover"]').trigger('click')
  await flushPromises()
  expect(mocks.push).toHaveBeenCalledExactlyOnceWith({
    path: '/play/game',
    query: { type: 'game', session: 'running', mode: 'takeover' },
  })
  expect(mocks.post).not.toHaveBeenCalled()
})

it('confirms ending a game and rejects a replaced session, even for the same game', async () => {
  await show()
  await wrapper.get('.live-frame .preview').trigger('click')
  await wrapper.get('[data-action="stop"]').trigger('click')
  expect(wrapper.text()).toContain('viewingHistory.confirmEndGame')
  expect(mocks.post).not.toHaveBeenCalled()
  mocks.get.mockResolvedValueOnce({ data: [{ ...active, session_id: 'changed' }] })
  const confirm = () => wrapper.get('.stream-choice button.bg-negative').trigger('click')
  await confirm()
  await flushPromises()
  expect(mocks.post).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('viewingHistory.streamChanged')
  await confirm()
  await flushPromises()
  expect(mocks.post).toHaveBeenCalledExactlyOnceWith('/api/coordinator/sessions/stop', {
    session_id: 'running',
  })
})

it('never silently joins a parked game that someone resumed meanwhile', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, devices: 0 }] : [],
  }))
  await show()
  mocks.get.mockResolvedValueOnce({ data: [active] })
  await wrapper.get('.live-frame .preview').trigger('click')
  await flushPromises()
  expect(wrapper.find('[data-action="join"]').exists()).toBe(true)
  expect(mocks.push).not.toHaveBeenCalled()
})

it('takes over a remote movie at its current position and pauses only after a local heartbeat', async () => {
  const { confirmPlayback } = await import('src/features/remote-control/mediaHandoff')
  await show({ contentType: 'movie' })
  const update = ws.onGlobalEvent.mock.calls[0][1]
  update({
    device_id: 'tv',
    media_guid: 'movie',
    media_type: 'movie',
    position_seconds: 4,
    is_playing: true,
  })
  await flushPromises()
  await wrapper.get('.live-frame .preview').trigger('click')
  expect(wrapper.find('[data-action="join"]').exists()).toBe(false)
  expect(mocks.push).not.toHaveBeenCalled()
  const playing = {
    media_guid: 'movie',
    media_type: 'movie',
    position_seconds: 55,
    is_playing: true,
  }
  mocks.get.mockResolvedValue({ data: { now_playing: playing } })
  await wrapper.get('[data-action="takeover"]').trigger('click')
  await flushPromises()
  expect(mocks.push).toHaveBeenCalledExactlyOnceWith({
    path: '/play/movie',
    query: { type: 'movie', t: '55' },
  })
  expect(mocks.post).not.toHaveBeenCalled()
  await confirmPlayback('movie', 56)
  expect(mocks.post).toHaveBeenCalledExactlyOnceWith('/api/devices/by-id/tv/commands', {
    command: 'pause',
    payload: { expected_media_guid: 'movie' },
  })
})

it('lets the user stop just one of two devices, and drops the open dialog on logout', async () => {
  await show({ contentType: 'movie' })
  const update = ws.onGlobalEvent.mock.calls[0][1]
  for (const id of ['tv', 'pc'])
    update({
      device_id: id,
      device_name: id.toUpperCase(),
      media_guid: 'movie',
      media_type: 'movie',
      is_playing: true,
    })
  await flushPromises()
  await wrapper.get('.live-frame .preview').trigger('click')
  const sources = wrapper.getComponent(QSelect)
  expect(sources.props('options').map((o) => o.label)).toEqual(['TV', 'PC'])
  sources.vm.$emit('update:modelValue', 1)
  await wrapper.get('[data-action="stop"]').trigger('click')
  await flushPromises()
  expect(mocks.post).toHaveBeenCalledExactlyOnceWith('/api/devices/by-id/pc/commands', {
    command: 'stop',
    payload: { expected_media_guid: 'movie' },
  })
  await wrapper.get('.live-frame .preview').trigger('click')
  auth.user = null
  await flushPromises()
  expect(wrapper.find('.stream-choice').exists()).toBe(false)
})

it.each(['takeover', 'stop'])(
  'targets only the PiP playback with %s and leaves the game connected',
  async (action) => {
    const { confirmPlayback } = await import('src/features/remote-control/mediaHandoff')
    const media = { playback_id: 'one', guid: 'movie', kind: 'movie', position: 56 }
    mocks.get.mockImplementation(async (path) => ({
      data: path.endsWith('sessions')
        ? [{ ...active, context: { media, media_age_seconds: 1 } }]
        : path.endsWith('continue-watching')
          ? [
              {
                guid: 'card',
                content_type: 'movie',
                movie_guid: 'movie',
                media_item: { guid: 'movie', title: 'Title' },
              },
            ]
          : [],
    }))
    await show()
    await wrapper.get('.session-pair [data-continue-id="card"] .preview').trigger('click')
    expect(wrapper.find('[data-action="join"]').exists()).toBe(false)
    await wrapper.get('[data-action="' + action + '"]').trigger('click')
    await flushPromises()
    if (action === 'takeover') {
      expect(mocks.push).toHaveBeenCalledExactlyOnceWith({
        path: '/play/movie',
        query: { type: 'movie', t: '57' },
      })
      expect(mocks.remove).not.toHaveBeenCalled()
      await confirmPlayback('movie', 58)
    } else expect(mocks.push).not.toHaveBeenCalled()
    expect(mocks.remove).toHaveBeenCalledExactlyOnceWith(
      '/api/devices/game/running/companion/one',
      { params: { media_guid: 'movie' } },
    )
    expect(mocks.post).not.toHaveBeenCalled()
  },
)

it('keeps the active frame when previews, year and progress are switched off', async () => {
  const movie = {
    guid: 'row',
    content_type: 'movie',
    progress_percentage: 35,
    media_item: { guid: 'film', year: 2020, title: 'Film' },
  }
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('continue-watching') ? [movie] : [],
  }))
  await show()
  ws.onGlobalEvent.mock.calls[0][1]({
    device_id: 'tv',
    media_guid: 'film',
    media_type: 'movie',
    position_seconds: 80,
    is_playing: true,
  })
  await flushPromises()
  expect(wrapper.text()).toContain('2020')
  expect(wrapper.findComponent({ name: 'LiveMediaPreview' }).exists()).toBe(true)
  expect(wrapper.get('q-linear-progress-stub').attributes('value')).toBe('0.35')
  fields.value = {
    live_preview: false,
    show_year: false,
    show_progress: false,
    resolution: '4K',
    local: true,
  }
  await flushPromises()
  expect(wrapper.find('.live-frame').exists()).toBe(true)
  expect(wrapper.findComponent({ name: 'LiveMediaPreview' }).exists()).toBe(false)
  expect(wrapper.find('q-linear-progress-stub').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('2020')
  expect(wrapper.text()).toContain('4K')
})

it('uses the same book for audiobook history, live controls and takeover', async () => {
  const book = {
    guid: 'row',
    content_type: 'books',
    media_item: { guid: 'book', title: 'Book', media_type: 'BOOKS' },
  }
  const now = {
    media_guid: 'book',
    media_type: 'audiobook',
    is_playing: true,
    position_seconds: 29,
  }
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('continue-watching')
      ? [book]
      : path.endsWith('/session')
        ? { now_playing: now }
        : [],
  }))
  await show({ contentType: 'book' })
  ws.onGlobalEvent.mock.calls[0][1]({ device_id: 'phone', ...now })
  await flushPromises()
  await wrapper.get('.live-frame .preview').trigger('click')
  expect(wrapper.find('[data-action="join"]').exists()).toBe(false)
  await wrapper.get('[data-action="takeover"]').trigger('click')
  await flushPromises()
  expect(mocks.push).toHaveBeenCalledExactlyOnceWith({
    path: '/play/book',
    query: { type: 'book', t: '29' },
  })
  expect(mocks.clearRemote).toHaveBeenCalledOnce()
  expect(mocks.post).not.toHaveBeenCalled()
  const { confirmPlayback } = await import('src/features/remote-control/mediaHandoff')
  await confirmPlayback('book', 30)
  expect(mocks.post).toHaveBeenCalledExactlyOnceWith('/api/devices/by-id/phone/commands', {
    command: 'pause',
    payload: { expected_media_guid: 'book' },
  })
})

it.each(['takeover', 'stop'])(
  'opens or closes the local audio player without restarting the song (%s)',
  async (action) => {
    mocks.audio.currentTrack = { guid: 'song' }
    mocks.audio.isPlaying = true
    ws.currentPlayback.value = { mediaGuid: 'song', mediaType: 'audio', isPlaying: true }
    mocks.get.mockImplementation(async (path) => ({
      data: path.endsWith('continue-watching')
        ? [
            {
              guid: 'history',
              content_type: 'music',
              song_guid: 'song',
              media_item: { guid: 'song', title: 'Song', media_type: 'SONGS' },
            },
          ]
        : [],
    }))
    await show({ contentType: 'music' })
    await wrapper.get('.live-frame .preview').trigger('click')
    expect(wrapper.find('[data-action="join"]').exists()).toBe(false)
    await wrapper.get('[data-action="' + action + '"]').trigger('click')
    await flushPromises()
    expect(mocks.audio.expanded).toBe(action === 'takeover')
    expect(mocks.audio.close).toHaveBeenCalledTimes(action === 'stop' ? 1 : 0)
    expect(mocks.push).not.toHaveBeenCalled()
    expect(mocks.music).not.toHaveBeenCalled()
    expect(mocks.post).not.toHaveBeenCalled()
  },
)

it('discards a pending transfer if the user switches accounts during the session read', async () => {
  await show({ contentType: 'movie' })
  const now = {
    device_id: 'tv',
    media_guid: 'movie',
    media_type: 'movie',
    is_playing: true,
    position_seconds: 19,
  }
  ws.onGlobalEvent.mock.calls[0][1](now)
  await flushPromises()
  await wrapper.get('.live-frame .preview').trigger('click')
  let resolve
  mocks.get.mockImplementationOnce(
    () =>
      new Promise((next) => {
        resolve = next
      }),
  )
  await wrapper.get('[data-action="takeover"]').trigger('click')
  auth.user = { guid: 'different' }
  resolve({ data: { now_playing: now } })
  await flushPromises()
  expect(mocks.push).not.toHaveBeenCalled()
  expect(mocks.post).not.toHaveBeenCalled()
  expect(wrapper.find('.stream-choice').exists()).toBe(false)
})

it('keeps a single live canvas across snapshot updates, failures and ticket rotation', async () => {
  let snapshot = 'YWJj'
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions')
      ? [{ ...active, preview: snapshot, preview_ticket: snapshot }]
      : [],
  }))
  await show()
  const card = wrapper.get('.preview-artwork')
  const canvas = card.get('canvas').element
  expect(card.get('.picture').element.contains(canvas)).toBe(false)
  snapshot = 'bmV3'
  await vi.advanceTimersByTimeAsync(8500)
  expect(card.get('.picture').attributes('src')).toContain('bmV3')
  expect(card.get('canvas').element).toBe(canvas)
  card.getComponent({ name: 'ArtworkImage' }).vm.$emit('error')
  await flushPromises()
  expect(card.find('.artwork-fallback').exists()).toBe(true)
  expect(card.get('canvas').element).toBe(canvas)
  snapshot = 'b2s='
  await vi.advanceTimersByTimeAsync(8500)
  expect(card.find('.artwork-fallback').exists()).toBe(false)
  expect(card.get('canvas').element).toBe(canvas)
})

it('uses the game library placeholder if Continue has no image', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, preview: null }] : [],
  }))
  await show()
  const fallback = wrapper.get('.preview-artwork .artwork-fallback')
  expect(fallback.attributes('style')).toContain('--cover-color')
  expect(fallback.get('q-icon-stub').attributes('name')).toBe('mdi-gamepad-variant')
})

it('shows only this stream clock and parking deadline, controlled independently', async () => {
  const session = {
    ...active,
    play_seconds: 54,
    parked: true,
    devices: 0,
    parked_seconds: 480,
    park_remaining_seconds: 720,
    input_idle_seconds: 9999,
  }
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [session] : [],
  }))
  await show()
  const card = wrapper.get('.live-frame')
  expect(card.get('.game-time').text()).toBe('0:54')
  expect(card.get('.parked-game').text()).toBe('12:00')
  expect(card.get('.parked-game').attributes('title')).toContain('8m')
  expect(card.get('.parked-game').attributes('aria-label')).toContain('common.gameRemaining')
  await vi.advanceTimersByTimeAsync(2000)
  expect(card.get('.parked-game').text()).toBe('11:58')
  expect(card.get('.game-time').text()).toBe('0:54')
  fields.value = { ...fields.value, show_play_time: false }
  await flushPromises()
  expect(card.find('.game-time').exists()).toBe(false)
  expect(card.find('.parked-game').exists()).toBe(true)
  fields.value = { ...fields.value, show_play_time: true, show_parking: false }
  await flushPromises()
  expect(card.find('.parked-game').exists()).toBe(false)
  expect(card.get('.game-time').text()).toBe('0:54')
})

it('never counts below zero, stops while parked and resyncs when the host resumes', async () => {
  let game = { ...active, parked: true, devices: 0, park_remaining_seconds: 2, play_seconds: 3630 }
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...game }] : [],
  }))
  await show()
  const card = wrapper.get('.live-frame')
  expect(card.get('.parked-game').text()).toBe('0:02')
  await vi.advanceTimersByTimeAsync(4000)
  expect(card.get('.parked-game').text()).toBe('0:00')
  expect(card.get('.game-time').text()).toBe('1:00:30')
  game = { ...game, parked: false, devices: 1, play_seconds: 3632 }
  await vi.advanceTimersByTimeAsync(4500)
  expect(card.find('.parked-game').exists()).toBe(false)
  expect(card.get('.game-time').text()).toBe('1:00:32')
  await vi.advanceTimersByTimeAsync(1000)
  expect(card.get('.game-time').text()).toBe('1:00:33')
})
