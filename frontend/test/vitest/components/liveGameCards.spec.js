import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import ContinueWatching from 'src/components/ContinueWatching.vue'

const mocks = vi.hoisted(() => ({ get: vi.fn(), push: vi.fn() }))
vi.mock('boot/axios', () => ({ api: { get: mocks.get } }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mocks.push }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
const ws = {
  currentPlayback: reactive({ value: {} }),
  onGlobalEvent: vi.fn(),
  offGlobalEvent: vi.fn(),
  onReconnected: vi.fn(),
  offReconnected: vi.fn(),
}
vi.mock('src/composables/useWebSocket', () => ({ useWebSocket: () => ws }))
const auth = reactive({ user: { guid: 'me' } })
vi.mock('stores/auth', () => ({ useAuthStore: () => auth }))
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
      stubs: {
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
  ws.onGlobalEvent.mockClear()
  auth.user = { guid: 'me' }
  mocks.push.mockReset()
  mocks.get.mockReset().mockImplementation(async (path) => ({
    data: path.endsWith('sessions')
      ? [active]
      : [
          { guid: 'movie', content_type: 'movie', media_item: { guid: 'movie', title: 'Movie' } },
          { guid: 'history', content_type: 'game', media_item: { guid: 'game', title: 'RDR' } },
        ],
  }))
})
afterEach(() => {
  wrapper.unmount()
  vi.useRealTimers()
})

it('promotes one live preview above history and joins the same session via TV play', async () => {
  await show()
  const cards = wrapper.findAll('[data-couch-item]')
  expect(cards).toHaveLength(2)
  expect(cards[0].classes()).toContain('live-frame')
  expect(cards[1].classes()).not.toContain('live-frame')
  expect(cards[0].attributes('aria-label')).toContain('viewingHistory.liveGame')
  expect(cards[0].text()).not.toContain('viewingHistory.liveGame')
  expect(cards[0].get('.content-overlay').text()).toBe('RDR')
  expect(cards[0].find('.content-overlay q-icon-stub').exists()).toBe(false)
  expect(cards[0].find('q-linear-progress-stub').exists()).toBe(false)
  expect(cards[1].find('q-linear-progress-stub').exists()).toBe(true)
  expect(cards[0].text()).not.toMatch(/2404x1080|60 FPS|23 ms|0\.4%|packetLoss/)
  expect(cards[0].find('.picture').attributes('src')).toBe('data:image/jpeg;base64,YWJj')
  await cards[0].trigger('tv-play')
  expect(mocks.push).toHaveBeenCalledWith({
    path: '/play/game',
    query: { type: 'game', session: 'running', mode: 'join' },
  })
  expect(wrapper.find('.takeover').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('viewingHistory.takeOverGame')
  await cards[0].trigger('click')
  await cards[0].get('.play-icon').trigger('click')
  await cards[0].trigger('keydown.enter')
  expect(mocks.push).toHaveBeenCalledTimes(4)
  for (const [route] of mocks.push.mock.calls) {
    expect(route.query).toEqual({ type: 'game', session: 'running', mode: 'join' })
  }
  mocks.get.mockResolvedValueOnce({ data: [] })
  await vi.advanceTimersByTimeAsync(15000)
  expect(wrapper.find('.live-frame').exists()).toBe(false)
  expect(wrapper.findAll('[data-couch-item]')).toHaveLength(2)
})

it('explains why a full session cannot be joined without adding a play prompt', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, devices: 2 }] : [],
  }))
  await show()
  expect(wrapper.get('.content-overlay').text()).toContain('viewingHistory.twoDevices')
  expect(wrapper.find('.takeover').exists()).toBe(false)
  expect(wrapper.find('.play-icon').exists()).toBe(false)
  const card = wrapper.get('[data-couch-item]')
  await card.trigger('click')
  await card.trigger('tv-play')
  expect(mocks.push).not.toHaveBeenCalled()
  expect(wrapper.find('q-linear-progress-stub').exists()).toBe(false)
})

it('never loads previews in movie rows', async () => {
  await show({ contentType: 'movie' })
  expect(mocks.get).toHaveBeenCalledWith('/api/lightrays/sessions', {
    params: { previews: false },
  })
  expect(wrapper.find('[data-couch-item="live-running"]').exists()).toBe(false)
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

it('tracks active devices independently without changing the action on a movie', async () => {
  await show({ contentType: 'movie' })
  const update = ws.onGlobalEvent.mock.calls[0][1]
  const movie = wrapper.get('[data-couch-item="movie"]')
  const event = { device_id: 'tv', media_guid: 'movie', is_playing: true }
  update(event)
  update({ ...event, device_id: 'pc' })
  update({ ...event, is_playing: false })
  await flushPromises()
  expect(movie.classes()).toContain('live-frame')
  await movie.trigger('click')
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
  expect(wrapper.get('.live-frame').attributes('data-couch-item')).toBe('row')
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

it('requests a preview ticket and keeps the snapshot under the live canvas', async () => {
  mocks.get.mockImplementation(async (path) => ({
    data: path.endsWith('sessions') ? [{ ...active, preview_ticket: 'card-only' }] : [],
  }))
  await show()
  expect(mocks.get).toHaveBeenCalledWith('/api/lightrays/sessions', {
    params: { previews: true, live_preview: true },
  })
  const picture = wrapper.get('.picture')
  expect(picture.get('canvas').attributes('aria-hidden')).toBe('true')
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
      wrapper.findAll('.live-frame').map((card) => card.attributes('data-couch-item'))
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

it('fetches a missing PiP episode once on a live change, then expires it without a fresh report', async () => {
  let lookups = 0
  let context = {}
  mocks.get.mockImplementation(async (path) => {
    if (path.endsWith('sessions')) return { data: [{ ...active, context }] }
    if (path.includes('devices')) return { data: { items: [] } }
    lookups++
    return {
      data: [
        {
          guid: 'card',
          episode_guid: lookups === 1 ? 'old' : 'new',
          content_type: 'episode',
          media_item: { title: 'Series' },
        },
      ],
    }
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
  const companion = { guid: 'sgu', kind: 'episode', paused: false, parked: false }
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
  expect(pair.attributes('role')).toBe('group')
  expect(pair.get('.session-link').attributes('aria-hidden')).toBe('true')
  const ids = () =>
    wrapper.findAll('[data-couch-item]').map((el) => el.attributes('data-couch-item'))
  expect(ids()).toEqual(['live-running', 'series-row', 'live-other', 'unrelated'])
  expect(pair.findAll('.continue-watching-card')).toHaveLength(2)
  await pair.get('[data-couch-item="live-running"]').trigger('click')
  expect(mocks.push.mock.calls[0][0].query.session).toBe('running')
  await pair.get('[data-couch-item="series-row"]').trigger('click')
  expect(mocks.push).toHaveBeenLastCalledWith('/media/series')
  companion.paused = true
  await vi.advanceTimersByTimeAsync(8500)
  expect(wrapper.find('.session-pair').exists()).toBe(false)
  expect(ids()).toEqual(['live-running', 'live-other', 'unrelated', 'series-row'])
})
