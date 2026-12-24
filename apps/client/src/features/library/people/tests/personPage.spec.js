import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import { QTabs, QTab, QBtn, QIcon, QSpinner } from 'quasar'
import de from 'src/i18n/de-DE'
import PersonPage from 'src/features/library/people/PersonPage.vue'

const service = vi.hoisted(() => ({
  getPerson: vi.fn(),
  getPersonCredits: vi.fn(),
  importPersonFilmography: vi.fn(),
  invalidatePerson: vi.fn(),
}))
const route = reactive({ params: { guid: 'person' } })
const ws = { subscribe: vi.fn(), unsubscribe: vi.fn() }
const push = vi.fn()
vi.mock('vue-router', () => ({ useRoute: () => route }))
vi.mock('src/features/library/people/personApi', () => service)
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => ws }))
const profile = {
  name: 'Lee Example',
  guid: 'person',
  known_for_department: 'Acting',
  tmdb_id: 7,
  metadata_imported: true,
  birthday: '1973-01-02',
  biography: 'A biography. '.repeat(100).trim(),
  external_links: [
    { url: 'https://example.org/', display_name: 'Homepage' },
    { url: 'javascript:void(0)', display_name: 'Unsafe' },
  ],
}
const film = { media_type: 'MOVIES', guid: 'film', title: 'The Film', release_date: '2021-12-01' }
const show = { media_type: 'SHOWS', guid: 'show', title: 'The Show', release_date: '2020-06-15' }

function render() {
  const i18n = createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })
  return mount(PersonPage, {
    global: {
      plugins: [i18n],
      mocks: { $router: { push, back: vi.fn() } },
      components: { QTabs, QTab, QBtn, QIcon, QSpinner },
      stubs: {
        MediaLoadingState: true,
        ArtworkImage: true,
        SearchGrid: {
          props: ['items'],
          template: '<div><slot v-for="item in items" :item="item" /></div>',
        },
        PosterCard: {
          props: ['type', 'title'],
          template: '<button class="poster" :data-type="type">{{ title }}</button>',
        },
      },
    },
  })
}

enableAutoUnmount(afterEach)
beforeEach(() => {
  vi.clearAllMocks()
  route.params.guid = 'person'
  service.getPerson.mockResolvedValue(profile)
  service.getPersonCredits.mockResolvedValue([])
})
afterEach(() => vi.useRealTimers())

it('opens the filmography first, merges roles and keeps the complete biography on Info', async () => {
  service.getPersonCredits.mockResolvedValue([
    { media_item: film, character: 'Rae' },
    { media_item: show, character: 'Sid' },
    { media_item: null },
    { media_item: film, job: 'Director' },
    { media_item: film, character: 'Rae' },
    { media_item: { ...film, guid: 'later', title: 'Later', release_date: '2024-12-01' } },
  ])
  const view = render()
  await flushPromises()
  expect(view.get('h1').text()).toBe(profile.name)
  expect(view.text()).toContain('Schauspiel')
  expect(view.text()).toContain('Januar')
  expect(view.findAll('.tab-count').map((x) => x.text())).toEqual(['2', '1'])
  expect(view.findAll('.poster').map((x) => x.text())).toEqual(['Later', 'The Film'])
  expect(view.text()).toContain('2021 · Rae, Director')
  expect(view.find('.person-biography').exists()).toBe(false)
  await view.get('#person-tab-shows').trigger('click')
  expect(view.get('.poster').attributes('data-type')).toBe('show')
  await view.get('.poster').trigger('click')
  expect(push).toHaveBeenCalledWith('/media/show')
  await view.get('#person-tab-info').trigger('click')
  expect(view.get('.person-biography').text()).toBe(profile.biography)
  expect(view.get('.person-links a').attributes('href')).toBe('https://example.org/')
  expect(view.text()).not.toContain('Unsafe')
  expect(view.find('.poster').exists()).toBe(false)
})

it('shows a profile while credits are in flight, then picks the first nonempty category', async () => {
  let finish
  service.getPersonCredits.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  const view = render()
  await flushPromises()
  expect(view.find('h1').exists()).toBe(true)
  expect(view.get('[role=status]').text()).toContain('Filmografie')
  finish([{ media_item: show }])
  await flushPromises()
  expect(view.find('#person-tab-movies').exists()).toBe(false)
  expect(view.get('.poster').text()).toBe('The Show')
})

it('keeps the active tab when a websocket refresh replaces credits without changing their count', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  service.getPersonCredits.mockResolvedValue([{ media_item: film }, { media_item: show }])
  const view = render()
  await flushPromises()
  await view.get('#person-tab-shows').trigger('click')
  const handler = ws.subscribe.mock.calls[0][2]
  service.getPersonCredits.mockResolvedValue([
    { media_item: film },
    { media_item: show, job: 'Producer' },
  ])
  await handler('person_credits_updated')
  expect(service.invalidatePerson).toHaveBeenCalledWith('person')
  expect(service.getPerson).toHaveBeenLastCalledWith('person', { autoImport: false })
  expect(view.text()).toContain('2020 · Producer')
  await vi.advanceTimersByTimeAsync(3000)
  expect(service.getPersonCredits).toHaveBeenCalledTimes(3)
  view.unmount()
  expect(ws.unsubscribe).toHaveBeenCalledWith('person', 'person', handler)
  await vi.advanceTimersByTimeAsync(6000)
  expect(service.getPersonCredits).toHaveBeenCalledTimes(3)
})

it('ignores a late response and cancels polling when navigating to a different person', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  service.getPerson.mockResolvedValueOnce({ ...profile, metadata_imported: false })
  service.getPersonCredits.mockResolvedValueOnce([{ media_item: film }])
  const view = render()
  await flushPromises()
  const handler = ws.subscribe.mock.calls[0][2]
  let finish
  service.getPersonCredits.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve
    }),
  )
  await vi.advanceTimersByTimeAsync(6000)
  expect(service.getPerson).toHaveBeenLastCalledWith('person', { autoImport: false })
  service.getPerson.mockResolvedValue({ ...profile, guid: 'other', name: 'New name' })
  route.params.guid = 'other'
  await nextTick()
  await flushPromises()
  finish([{ media_item: film }])
  await handler('person_credits_updated')
  await vi.advanceTimersByTimeAsync(15000)
  expect(ws.unsubscribe).toHaveBeenCalledWith('person', 'person', handler)
  expect(service.getPersonCredits).toHaveBeenCalledTimes(3)
  expect(view.get('h1').text()).toBe('New name')
  expect(view.find('.poster').exists()).toBe(false)
  expect(view.text()).toContain('Noch keine Filmografie')
})

it('offers a retry instead of an empty result if credits fail', async () => {
  service.getPersonCredits
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValue([{ media_item: film }])
  const view = render()
  await flushPromises()
  expect(view.get('[role=alert]').text()).toContain('Filmografie')
  expect(view.text()).not.toContain('Noch keine Filmografie')
  await view.get('[role=alert] button').trigger('click')
  await flushPromises()
  expect(view.get('.poster').text()).toBe('The Film')
  expect(service.importPersonFilmography).not.toHaveBeenCalled()
})
