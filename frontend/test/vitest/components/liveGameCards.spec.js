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
  expect(cards[0].find('.live-game').exists()).toBe(true)
  expect(cards[0].find('.picture').attributes('src')).toBe('data:image/jpeg;base64,YWJj')
  await cards[0].trigger('tv-play')
  expect(mocks.push).toHaveBeenCalledWith({
    path: '/play/game',
    query: { type: 'game', session: 'running', mode: 'join' },
  })
  await wrapper.get('.takeover').trigger('click')
  expect(mocks.push).toHaveBeenLastCalledWith({
    path: '/play/game',
    query: { type: 'game', session: 'running', mode: 'takeover' },
  })
  mocks.get.mockResolvedValueOnce({ data: [] })
  await vi.advanceTimersByTimeAsync(15000)
  expect(wrapper.find('.live-game').exists()).toBe(false)
  expect(wrapper.findAll('[data-couch-item]')).toHaveLength(2)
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
