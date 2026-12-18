import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import { QBtn, QCard, QIcon, QSeparator, ClosePopup } from 'quasar'
import PosterCard from 'src/components/PosterCard.vue'
import { setRecommendationPreference } from 'src/services/mediaComponentsService'

vi.mock('src/stores/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('boot/axios', () => ({ api }))
vi.mock('src/composables/useApiResponseCache', () => ({ invalidateApiCache: vi.fn() }))
vi.mock('src/composables/useUnifiedMedia', () => ({ invalidateMediaCache: vi.fn() }))
vi.mock('src/services/mediaComponentsService', () => ({
  getRecommendationPreference: vi.fn(async () => ({ hidden: false })),
  setRecommendationPreference: vi.fn(async () => ({ hidden: true })),
}))

const guid = '81790e92-18b5-48ef-b809-7713ae673277'
function render(media, reload = vi.fn()) {
  return mount(PosterCard, {
    props: { title: 'Show', type: 'show', media },
    global: {
      mocks: { $t: (key) => key },
      provide: { reloadPosterRows: reload },
      components: { QCard, QBtn, QIcon, QSeparator },
      directives: { ClosePopup },
      stubs: { QDialog: { name: 'QDialog', template: '<div><slot /></div>' }, ArtworkImage: true },
    },
  })
}
it('loads feedback only on demand and refreshes the rows once after editing', async () => {
  const reload = vi.fn()
  api.get.mockResolvedValue({ data: { is_favorited: false } })
  api.post.mockResolvedValue({ data: { is_favorited: true } })
  const wrapper = render(
    { media_type: 'SHOWS', media_item_guid: guid, guid: 'list-row', overview: 'Story' },
    reload,
  )
  expect(api.get).not.toHaveBeenCalled()
  await wrapper.get('.poster-actions').trigger('click')
  await vi.waitFor(() => expect(wrapper.text()).toContain('Story'))
  await flushPromises()
  expect(api.get).toHaveBeenCalledWith('/api/favorites/shows/' + guid + '/status')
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
it('keeps unsupported results and episode posters free of title actions', () => {
  for (const item of [
    { guid: 'tmdb:42', media_type: 'MOVIES' },
    { guid, media_type: 'EPISODES' },
  ]) {
    const wrapper = render(item)
    expect(wrapper.find('.poster-actions').exists()).toBe(false)
    wrapper.unmount()
  }
})

it.each([
  ['contextmenu', {}],
  ['keydown', { key: 'F10', shiftKey: true }],
])('opens the preview with %s without navigating', async (event, options) => {
  api.get.mockResolvedValue({ data: { is_favorited: false } })
  const wrapper = render({ media_type: 'SHOWS', guid, overview: 'Preview text' })
  await wrapper.trigger(event, options)
  await vi.waitFor(() => expect(wrapper.text()).toContain('Preview text'))
  expect(wrapper.emitted('click')).toBeUndefined()
  wrapper.unmount()
})
