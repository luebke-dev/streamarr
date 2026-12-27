import { mount, flushPromises } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import MediaHeroSection from '../MediaHeroSection.vue'
import EpisodeListItem from '../EpisodeListItem.vue'

const api = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: { guid: 'viewer' } }) }))
vi.mock('src/platform/authStorage', () => ({ getConfiguredServerUrl: () => '' }))
vi.mock('src/features/downloads/offlineLibrary', () => ({ offlineScope: () => null }))
vi.mock('src/features/downloads/deviceDownloads', () => ({ deviceCopy: () => null }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useIntersection: () => ({ isIntersecting: ref(true) }),
}))

const guid = '00000000-0000-4000-8000-000000000001'
const episode = { guid, title: 'Chapter 1', media_type: 'EPISODES', min_age: 16 }
const options = {
  mocks: { $t: (key) => key },
  stubs: { ArtworkImage: { props: ['src'], template: '<img :src="src">' } },
}
const views = []
const hero = (media, props = {}) => {
  const view = mount(MediaHeroSection, {
    props: {
      media,
      title: media.title,
      posterUrl: '/parent.jpg',
      backdropUrl: '/wide.jpg',
      ...props,
    },
    global: options,
  })
  views.push(view)
  return view
}
beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('IntersectionObserver', class {})
  api.post.mockReset().mockResolvedValue({
    data: { [guid]: { resolution: '1080p', hdr: true, local: true, progress: 25, hide_age: true } },
  })
})
afterEach(() => {
  views.splice(0).forEach((view) => view.unmount())
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

it('shares a badge lookup for a still and a detail cover, even when the art is inherited', async () => {
  const view = hero(episode, { seasonShow: { guid: guid.replace('1', '9') } })
  const row = mount(EpisodeListItem, { props: { episode }, global: options })
  views.push(row)
  await nextTick()
  await vi.advanceTimersByTimeAsync(30)
  await flushPromises()
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/overlays/badges', [guid])
  for (const wrapper of views) {
    expect(wrapper.findAll('.file-badges')).toHaveLength(1)
    expect(wrapper.get('.file-badges').text()).toContain('1080p')
    expect(wrapper.get('.file-badges').text()).toContain('HDR')
    expect(wrapper.get('[aria-label="common.posterProgress"]').exists()).toBe(true)
    expect(wrapper.find('.age-badge').exists()).toBe(false)
  }
  expect(view.get('.hero-cover img').attributes('src')).toBe('/parent.jpg')
  expect(view.get('.hero-art').attributes('src')).toBe('/wide.jpg')
  await row.get('.episode-thumbnail').trigger('click')
  expect(row.emitted('view-child')).toEqual([[episode]])
})

it('uses the specific library response when switching between a film and an album', async () => {
  const album = { guid: guid.replace(/1$/, '2'), title: 'Album', media_type: 'ALBUMS' }
  const view = hero({ guid, media_type: 'MOVIES', title: 'Film' })
  await vi.advanceTimersByTimeAsync(30)
  expect(view.find('.portrait-hero .file-badges').exists()).toBe(true)
  api.post.mockResolvedValueOnce({ data: { [album.guid]: { format: 'FLAC' } } })
  await view.setProps({ media: album, music: true })
  expect(view.find('.file-badges').exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(30)
  expect(view.get('.record-hero .file-badges').text()).toBe('FLAC')
  expect(view.find('[aria-label="common.posterProgress"]').exists()).toBe(false)
})

it('uses the library fallback and badges even without an image, but skips external previews', async () => {
  hero({ title: 'Preview', id: 1, source: 'tmdb' })
  const media = { ...episode, guid: guid.replace('1', '3') }
  const cover = hero(media, { posterUrl: null })
  const row = mount(EpisodeListItem, { props: { episode: media }, global: options })
  views.push(row)
  await nextTick()
  await vi.advanceTimersByTimeAsync(30)
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/overlays/badges', [media.guid])
  for (const card of [cover, row]) {
    expect(card.find('.artwork-fallback .mdi-television').exists()).toBe(true)
  }
  expect(row.find('.text-caption').exists()).toBe(false)
  expect(row.find('img').exists()).toBe(false)
})
