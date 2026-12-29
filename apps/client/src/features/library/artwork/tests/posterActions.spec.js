import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { QBtn, QCard, QIcon, QSeparator, ClosePopup } from 'quasar'
import PosterCard from 'src/features/library/artwork/PosterCard.vue'
import { setRecommendationPreference } from 'src/features/library/recommendations'

vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), delete: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/api/responseCache', () => ({ invalidateApiCache: vi.fn() }))
vi.mock('src/features/library/mediaApi', () => ({ invalidateMediaCache: vi.fn() }))
vi.mock('src/features/library/recommendations', () => ({
  setRecommendationPreference: vi.fn(async (_, hidden) => ({ hidden })),
}))

const guid = '81790e92-18b5-48ef-b809-7713ae673277'
const neutral = { is_favorite: false, is_recommendation_hidden: false }
function render(media, reload = vi.fn()) {
  return mount(PosterCard, {
    props: { title: 'Show', type: 'show', media },
    global: {
      mocks: { $t: (key) => key },
      provide: { reloadPosterRows: reload },
      components: { QCard, QBtn, QIcon, QSeparator },
      directives: { ClosePopup },
      stubs: {
        QDialog: { name: 'QDialog', props: ['modelValue'], template: '<div><slot /></div>' },
        ArtworkImage: true,
      },
    },
  })
}
it('opens details on a short tap without rendering a menu button or loading the preview', async () => {
  const wrapper = render({ media_type: 'MOVIES', guid })
  expect(wrapper.find('button, .mdi-dots-horizontal').exists()).toBe(false)
  expect(wrapper.attributes('aria-keyshortcuts')).toBe('Shift+F10')
  await wrapper.trigger('click')
  expect(wrapper.emitted('click')).toHaveLength(1)
  expect(api.get).not.toHaveBeenCalled()
  wrapper.unmount()
})

it('loads feedback only on demand and refreshes the rows once after editing', async () => {
  const reload = vi.fn()
  api.get.mockResolvedValue({ data: neutral })
  api.post.mockResolvedValue({ data: { is_favorited: true } })
  const wrapper = render(
    { media_type: 'SHOWS', media_item_guid: guid, guid: 'list-row', overview: 'Story' },
    reload,
  )
  expect(api.get).not.toHaveBeenCalled()
  await wrapper.trigger('contextmenu')
  await vi.waitFor(() => expect(wrapper.text()).toContain('Story'))
  await flushPromises()
  expect(api.get).toHaveBeenCalledExactlyOnceWith(
    '/api/media/' + guid + '/user-data?include_description=true',
  )
  await wrapper.get('[aria-pressed="false"].q-btn').trigger('click')
  await flushPromises()
  expect(api.post).toHaveBeenCalledWith('/api/favorites/shows/' + guid)
  await wrapper.get('[aria-label="mediaDetail.hideRecommendation"]').trigger('click')
  await flushPromises()
  expect(setRecommendationPreference).toHaveBeenCalledWith(guid, true)
  expect(wrapper.emitted('click')).toBeUndefined()
  expect(reload).not.toHaveBeenCalled()
  wrapper.getComponent({ name: 'QDialog' }).vm.$emit('hide')
  expect(reload).toHaveBeenCalledOnce()
  wrapper.unmount()
})
it.each([
  ['cached home', { overview: 'English overview', description: 'English description' }],
  ['compact library', {}],
])('uses the localized description for a %s row without flashing the original', async (_, row) => {
  const pending = Promise.withResolvers()
  api.get.mockClear().mockReturnValueOnce(pending.promise)
  const wrapper = render({ ...row, media_type: 'GAMES', guid })
  expect(api.get).not.toHaveBeenCalled()
  await wrapper.trigger('contextmenu')
  await vi.waitFor(() => expect(api.get).toHaveBeenCalledOnce())
  expect(wrapper.text()).not.toContain('English')
  pending.resolve({ data: { ...neutral, description: 'Deutsche Geschichte' } })
  await flushPromises()
  expect(wrapper.get('.preview-summary').text()).toBe('Deutsche Geschichte')
  expect(api.get).toHaveBeenCalledOnce()
  wrapper.unmount()
})

it('does not resurrect a removed description from a stale row', async () => {
  api.get.mockResolvedValueOnce({ data: { ...neutral, description: null } })
  const wrapper = render({ media_type: 'MOVIES', guid, overview: 'Obsolete' })
  await wrapper.trigger('contextmenu')
  await vi.waitFor(() => expect(wrapper.find('.recommendation-opt-out').exists()).toBe(true))
  expect(wrapper.text()).not.toContain('Obsolete')
  wrapper.unmount()
})

it('falls back to the cached description if the preview request fails', async () => {
  api.get.mockRejectedValueOnce(new Error('offline'))
  const wrapper = render({
    media_type: 'SHOWS',
    guid,
    overview: 'Original',
    description: 'Gespeichert',
  })
  await wrapper.trigger('contextmenu')
  await vi.waitFor(() => expect(wrapper.get('.preview-summary').text()).toBe('Gespeichert'))
  wrapper.unmount()
})

it('reopens during the closing animation without fetching the same preview twice', async () => {
  api.get.mockClear().mockResolvedValue({ data: neutral })
  const wrapper = render({ media_type: 'MOVIES', guid })
  await wrapper.trigger('contextmenu')
  await vi.waitFor(() => expect(wrapper.findComponent({ name: 'QDialog' }).exists()).toBe(true))
  const dialog = wrapper.getComponent({ name: 'QDialog' })
  dialog.vm.$emit('update:modelValue', false)
  await flushPromises()
  expect(dialog.props('modelValue')).toBe(false)
  await wrapper.trigger('keydown', { key: 'F10', shiftKey: true })
  expect(dialog.props('modelValue')).toBe(true)
  expect(api.get).toHaveBeenCalledOnce()
  wrapper.unmount()
})
it('undoes an exclusion without adding a positive rating', async () => {
  api.get.mockResolvedValue({ data: { ...neutral, is_recommendation_hidden: true } })
  setRecommendationPreference.mockResolvedValueOnce({ hidden: false })
  const wrapper = render({ media_type: 'MOVIES', guid })
  await wrapper.trigger('contextmenu')
  await flushPromises()
  await wrapper.get('[aria-label="mediaDetail.undoRecommendation"]').trigger('click')
  await flushPromises()
  expect(setRecommendationPreference).toHaveBeenLastCalledWith(guid, false)
  expect(wrapper.get('.recommendation-opt-out').attributes('aria-pressed')).toBe('false')
  wrapper.unmount()
})
it('keeps external results and non-catalog images free of title actions', async () => {
  for (const item of [
    { guid: 'tmdb:42', media_type: 'MOVIES' },
    { guid, media_type: 'PHOTOS' },
    { guid, media_type: 'HOME_VIDEOS' },
    { guid, media_type: 'PERSON' },
  ]) {
    const wrapper = render(item)
    expect(wrapper.attributes('aria-keyshortcuts')).toBeUndefined()
    await wrapper.trigger('contextmenu')
    await flushPromises()
    expect(wrapper.find('.poster-preview').exists()).toBe(false)
    wrapper.unmount()
  }
})

it.each([
  ['contextmenu', {}],
  ['keydown', { key: 'F10', shiftKey: true }],
])('opens the preview with %s without navigating', async (event, options) => {
  api.get.mockResolvedValue({ data: neutral })
  const wrapper = render({ media_type: 'SHOWS', guid, overview: 'Preview text' })
  await wrapper.trigger(event, options)
  await vi.waitFor(() => expect(wrapper.text()).toContain('Preview text'))
  expect(wrapper.emitted('click')).toBeUndefined()
  wrapper.unmount()
})

it.each([
  ['MOVIES', 'movies'],
  ['SHOWS', 'shows'],
  ['SEASONS', 'shows'],
  ['EPISODES', 'shows'],
  ['GAMES', 'games'],
  ['ALBUMS', 'music'],
  ['ARTISTS', 'music'],
  ['SONGS', 'music'],
  ['AUTHORS', 'books'],
  ['BOOKS', 'books'],
  ['AUDIOBOOK_CHAPTERS', 'books'],
])('supports only opt-out and the right favorites library on %s', async (kind, library) => {
  api.get.mockResolvedValue({ data: neutral })
  const wrapper = render({ media_type: kind, guid, parent_guid: 'other' })
  await wrapper.trigger('contextmenu')
  await vi.waitFor(() => expect(wrapper.findAll('.recommendation-opt-out')).toHaveLength(1))
  expect(wrapper.find('[class*="mdi-thumb-up"]').exists()).toBe(false)
  const pressed = () => wrapper.get('.recommendation-opt-out').attributes('aria-pressed')
  expect(pressed()).toBe('false')
  await wrapper.get('[aria-label="mediaDetail.hideRecommendation"]').trigger('click')
  await flushPromises()
  expect(pressed()).toBe('true')
  await wrapper.get('[aria-label="mediaDetail.undoRecommendation"]').trigger('click')
  await flushPromises()
  expect(pressed()).toBe('false')
  api.post.mockResolvedValueOnce({ data: { is_favorited: true } })
  await wrapper.get('[aria-pressed="false"].q-btn').trigger('click')
  await flushPromises()
  expect(api.post).toHaveBeenLastCalledWith('/api/favorites/' + library + '/' + guid)
  wrapper.unmount()
})
