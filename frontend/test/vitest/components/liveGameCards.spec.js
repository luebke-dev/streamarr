import { mount, flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import ContinueWatching from 'src/components/ContinueWatching.vue'

const mocks = vi.hoisted(() => ({ get: vi.fn(), push: vi.fn() }))
vi.mock('boot/axios', () => ({ api: { get: mocks.get } }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: mocks.push }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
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
  expect(cards[0].classes()).toContain('live-game')
  expect(cards[1].classes()).not.toContain('live-game')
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
  expect(wrapper.find('.live-game').exists()).toBe(false)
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
  expect(mocks.get).toHaveBeenCalledTimes(1)
  expect(wrapper.find('.live-game').exists()).toBe(false)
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
  expect(wrapper.find('.live-game').exists()).toBe(false)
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
