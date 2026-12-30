import { createPinia } from 'pinia'
import { flushPromises, mount } from '@vue/test-utils'
import { QBtn, QCarousel, QCarouselControl, QCarouselSlide, QIcon } from 'quasar'
import { afterEach, expect, it, vi } from 'vitest'
import { sectionListBySource } from 'src/features/library/lists/sectionLists'
import { api } from 'src/shared/api/client'
import { useMediaRowActions } from 'src/features/library/home/useMediaSection'
import { playLibraryMusic } from 'src/features/music/musicPlayback'
import { getGenresWithItems } from 'src/features/search/searchApi'
import AllGenresSection from 'src/features/library/sections/AllGenresSection.vue'
import HeroCarouselSection from 'src/features/library/sections/HeroCarouselSection.vue'
import MusicLibraryLinks from 'src/features/library/sections/MusicLibraryLinks.vue'
import MusicMixCards from 'src/features/music/MusicMixCards.vue'

vi.mock('src/features/library/lists/sectionLists', () => ({ sectionListBySource: vi.fn() }))
const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn() } }))
vi.mock('src/features/music/musicPlayback', () => ({ playLibraryMusic: vi.fn() }))
vi.mock('src/features/search/searchApi', () => ({ getGenresWithItems: vi.fn() }))

const album = {
  id: 'album-1',
  in_library: true,
  type: 'music',
  music_type: 'album',
  title: 'Album',
  description: 'The Artist',
  release_date: '1993-11-09',
  poster_path: '/api/media/album-1/images/poster/content/cover.jpg',
}
const song = {
  guid: 'song-1',
  title: 'Song',
  media_type: 'SONGS',
  extra_data: { artist: 'The Artist' },
}
const config = () => ({
  plugins: [createPinia()],
  mocks: { $t: (key) => key },
  components: { QIcon, QBtn, QCarousel, QCarouselControl, QCarouselSlide },
  stubs: {
    // Keep requests pending so a loading slot would expose a duplicate title.
    ArtworkImage: { template: '<div><slot name="loading" /></div>' },
    QCard: { template: '<div><slot /></div>' },
    QSkeleton: true,
  },
})

async function hero(rendered_items, mediaType = 'MUSIC') {
  const view = mount(HeroCarouselSection, {
    props: { section: { rendered_items }, mediaType },
    global: config(),
  })
  await flushPromises()
  return view
}
afterEach(() => vi.clearAllMocks())

it.each([
  ['BOOKS', false, 'common.read'],
  [null, true, 'common.listen'],
])('uses the book player in the %s carousel', async (mediaType, audio, label) => {
  const { playItem } = useMediaRowActions()
  const item = {
    guid: 'book',
    media_type: 'BOOKS',
    is_audiobook: audio,
    title: 'Book',
    poster_path: '/cover.jpg',
  }
  const view = mount(HeroCarouselSection, {
    props: { section: { rendered_items: [item] }, mediaType, onPlayItem: playItem },
    global: config(),
  })
  try {
    const play = view.get('.hero-btn-primary')
    expect(play.attributes('aria-label')).toBe(label)
    await play.trigger('click')
    expect(push).toHaveBeenCalledWith('/play/book?type=book')
    expect(api.get).not.toHaveBeenCalled()
  } finally {
    view.unmount()
  }
})

it('keeps the complete mixed ranking as rendered, without a second chart request', async () => {
  const kinds = ['MOVIES', 'SHOWS', 'GAMES', 'ALBUMS', 'BOOKS']
  const cards = Array.from({ length: 20 }, (_, i) => ({
    guid: String(i),
    title: String(i),
    media_type: kinds[i % kinds.length],
    poster_path: '/poster.jpg',
  }))
  const view = await hero(cards, null)
  try {
    expect(view.getComponent({ name: 'HeroCarousel' }).props('items')).toEqual(cards)
    expect(api.get).not.toHaveBeenCalled()
    expect(sectionListBySource).not.toHaveBeenCalled()
  } finally {
    view.unmount()
  }
})

it.each([null, 'MOVIES', 'SHOWS'])(
  'uses title artwork in the %s hero without fetching details, falling back per slide',
  async (mediaType) => {
    const first = {
      guid: 'first',
      title: 'First',
      media_type: mediaType || 'MOVIES',
      backdrop_path: '/hero.jpg',
      release_date: '2021-06-18',
      vote_average: 8.6,
      extra_data: { logo_path: '/first.png' },
    }
    const second = { ...first, guid: 'next', title: 'Next', extra_data: null }
    const view = await hero([first, second], mediaType)
    try {
      const logo = view.get('.carousel-title .title-logo')
      expect(view.find('.hero-label').exists()).toBe(false)
      expect(decodeURIComponent(logo.attributes('src'))).toContain('/w500/first.png')
      expect(logo.attributes('alt')).toBe('First')
      expect(view.get('.carousel-title').text()).toBe('')
      expect(view.find('.mdi-star').exists()).toBe(false)
      expect(view.get('.hero-slide').text()).not.toContain('8.6')
      expect(view.find('.mdi-information-outline').exists()).toBe(false)
      await view.get('.hero-details').trigger('click')
      expect(view.emitted('navigate-to-item')).toEqual([[first]])
      expect(view.emitted('play-item')).toBeUndefined()
      expect(view.get('.hero-slide').text()).not.toContain('2021')
      expect(api.get).not.toHaveBeenCalled()
      await logo.trigger('error')
      expect(view.get('.carousel-title').text()).toBe('First')
      expect(view.find('.title-logo').exists()).toBe(false)
      const carousel = view.getComponent(QCarousel)
      carousel.vm.$emit('update:modelValue', 2)
      await flushPromises()
      expect(view.get('.carousel-title').text()).toBe('Next')
      expect(view.find('.title-logo').exists()).toBe(false)
    } finally {
      view.unmount()
    }
  },
)

it('keeps show heroes free of episode labels and resolves the right episode only on play', async () => {
  const rendered_items = Array.from({ length: 10 }, (_, i) => ({
    guid: 'show-' + i,
    media_type: 'SHOWS',
    backdrop_path: '/hero.jpg',
    title: 'Show ' + i,
  }))
  api.get.mockResolvedValueOnce({ data: { status: 'available', target_guid: 'next-episode' } })
  const { playItem } = useMediaRowActions()
  const view = mount(HeroCarouselSection, {
    props: { section: { rendered_items }, mediaType: 'SHOWS', onPlayItem: playItem },
    global: config(),
  })
  try {
    await flushPromises()
    view.getComponent(QCarousel).vm.$emit('update:modelValue', 2)
    await flushPromises()
    expect(api.get).not.toHaveBeenCalled()
    expect(view.find('.carousel-subtitle').exists()).toBe(false)
    const play = view.get('.hero-btn-primary')
    expect(play.attributes('aria-label')).toBe('common.watch')
    await play.trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenCalledExactlyOnceWith('/api/media/show-1/availability', {
      params: undefined,
    })
    expect(push).toHaveBeenCalledExactlyOnceWith('/play/next-episode?type=episode')
  } finally {
    view.unmount()
  }
})

it('lets the server select the next episode within the selected season', async () => {
  const { playItem } = useMediaRowActions()
  api.get.mockResolvedValueOnce({ data: { status: 'downloadable', target_guid: 's02e05' } })
  await playItem({ type: 'season', in_library: true, id: 'season-2' })
  expect(api.get).toHaveBeenCalledExactlyOnceWith('/api/media/season-2/availability', {
    params: undefined,
  })
  expect(push).toHaveBeenCalledExactlyOnceWith('/play/s02e05?type=episode')
})

it.each(['restricted', 'request', 'unavailable'])(
  'opens details when the episode is %s',
  async (status) => {
    const { playItem } = useMediaRowActions()
    api.get.mockResolvedValueOnce({ data: { status, target_guid: 'blocked' } })
    await playItem({ media_type: 'SHOWS', guid: 'show' })
    expect(push).toHaveBeenCalledExactlyOnceWith('/media/show')
    expect(api.get).toHaveBeenCalledTimes(1)
  },
)

it('plays an explicit episode directly, without resolving a different one', async () => {
  await useMediaRowActions().playItem({ guid: 'episode', media_type: 'EPISODES' })
  expect(api.get).not.toHaveBeenCalled()
  expect(push).toHaveBeenCalledExactlyOnceWith('/play/episode?type=episode')
})

it.each(['AUTHORS', 'GAMES', 'UNKNOWN'])(
  'does not open a player for a non-playable %s card',
  async (media_type) => {
    const item = {
      media_type,
      guid: 'catalog-item',
      title: 'Entry',
      backdrop_path: '/hero.jpg',
      availability_status: 'downloadable',
    }
    const view = await hero([item], null)
    try {
      expect(view.get('.carousel-title').text()).toBe('Entry')
      expect(view.find('.hero-btn-primary').exists()).toBe(false)
      await useMediaRowActions().playItem(item)
      expect(push).toHaveBeenCalledExactlyOnceWith('/media/catalog-item')
    } finally {
      view.unmount()
    }
  },
)

it('offers only music filters in the library and leaves search to the main navigation', () => {
  const view = mount(MusicLibraryLinks, {
    global: { components: { QBtn, QIcon } },
  })
  const filters = view.get('nav').findAllComponents(QBtn)
  expect(filters.map((button) => button.props('to'))).toEqual([
    { path: '/search', query: { availability: 'ready', media_type: 'ALBUMS' } },
    { path: '/search', query: { availability: 'ready', media_type: 'ARTISTS' } },
    { path: '/search', query: { availability: 'ready', media_type: 'SONGS' } },
    {
      path: '/search',
      query: { availability: 'ready', media_type: 'MUSIC', is_favorite: 'true' },
    },
  ])
  view.unmount()
})

it('keeps music navigation without repeating the hero as a row of posters', async () => {
  const view = await hero([
    song,
    album,
    album,
    { guid: 'movie', media_type: 'MOVIES', title: 'Movie' },
  ])
  const current = { ...album, guid: album.id }
  expect(view.get('.carousel-title').text()).toBe(album.title)
  expect(view.get('.carousel-subtitle').text()).toBe('audioPlayer.albumType · The Artist')
  expect(view.get('.hero-btn-primary').attributes('aria-label')).toBe('common.listen')
  expect(view.find('.media-row').exists()).toBe(false)
  expect(view.findAll('nav')).toHaveLength(1)
  expect(view.getComponent({ name: 'HeroCarousel' }).props('items')).toEqual([current, song])
  await view.get('.hero-btn-primary').trigger('click')
  await view.get('.hero-details').trigger('click')
  view.getComponent(QCarousel).vm.$emit('update:modelValue', 2)
  await flushPromises()
  await view.get('.hero-details').trigger('tv-play')
  await view.get('.hero-details').trigger('click')
  expect(view.emitted('play-item')).toEqual([[current], [song]])
  expect(view.emitted('navigate-to-item')).toEqual([[current], [song]])
  view.unmount()
})

it('offers only listen and details in the hero, even for a single album without artwork', async () => {
  const view = await hero([{ ...album, poster_path: null }])
  expect(view.find('.hero-cover .mdi-album').exists()).toBe(true)
  expect(view.find('.hero-carousel-controls').exists()).toBe(false)
  expect(view.find('.media-row').exists()).toBe(false)
  expect(view.findAll('nav')).toHaveLength(1)
  const actions = view.get('.carousel-actions').findAll('button')
  expect(actions.map((button) => button.attributes('aria-label'))).toEqual(['common.listen'])
  expect(view.get('.hero-details').attributes('aria-label')).toBe('common.moreInfo · Album')
  expect(api.get).not.toHaveBeenCalled()
  view.unmount()
})

it('opens this account’s weekly radar as an existing playlist, even without local songs', async () => {
  sectionListBySource.mockResolvedValueOnce({ guid: 'radar', name: 'Release Radar', item_count: 7 })
  const view = await hero([])
  expect(sectionListBySource).toHaveBeenCalledWith('music:release-radar')
  const card = view.get('.release-radar')
  expect(card.text()).toContain('Release Radar')
  expect(card.text()).toContain('7')
  await card.trigger('click')
  expect(push).toHaveBeenCalledWith('/playlists/radar')
  view.unmount()
})

it('keeps radar navigation without offering unplayable mixes in a metadata-only library', async () => {
  sectionListBySource.mockResolvedValueOnce({ guid: 'radar', name: 'Release Radar', item_count: 2 })
  const view = mount(MusicMixCards, { props: { radarOnly: true }, global: config() })
  await flushPromises()
  expect(view.findAll('.music-mix')).toHaveLength(1)
  await view.get('.release-radar').trigger('click')
  expect(push).toHaveBeenCalledWith('/playlists/radar')
  view.unmount()
})

it('leaves navigation available when the selection is empty', async () => {
  const view = await hero([])
  expect(view.findAll('nav')).toHaveLength(1)
  expect(view.find('.hero-carousel-wrapper').exists()).toBe(false)
  expect(api.get).not.toHaveBeenCalled()
  view.unmount()
})

it('plays an album from a genre row through the audio player, without opening a video route', async () => {
  getGenresWithItems.mockResolvedValueOnce([{ id: 1, name: 'Hip-Hop', items: [album] }])
  const { playItem } = useMediaRowActions()
  playLibraryMusic.mockResolvedValueOnce(true)
  const view = mount(AllGenresSection, {
    props: { section: {}, mediaType: 'MUSIC', onPlayItem: playItem },
    global: config(),
  })
  await flushPromises()
  await view.get('[data-couch-item="album-1"]').trigger('tv-play')
  await flushPromises()
  expect(playLibraryMusic).toHaveBeenCalledWith({ ...album, guid: album.id })
  expect(push).not.toHaveBeenCalled()
  view.unmount()
})

it.each(['GAMES', null])(
  'shows IGDB games with artwork, without a year or a false Play button (%s)',
  async (mediaType) => {
    const item = {
      guid: 'game-1',
      title: 'Star Meadow',
      media_type: 'GAMES',
      availability_status: 'unknown',
      release_date: '2022-10-25',
      backdrop_path: '/hero.jpg',
      description: 'Travel through meadows',
    }
    const view = mount(HeroCarouselSection, {
      props: { section: { rendered_items: [item] }, mediaType },
      global: config(),
    })
    try {
      await flushPromises()
      expect(view.get('.hero-slide').text()).not.toContain('2022')
      expect(view.find('.hero-label').exists()).toBe(false)
      expect(view.find('.mdi-star').exists()).toBe(false)
      expect(view.find('.hero-btn-primary').exists()).toBe(false)
      await view.get('.hero-details').trigger('tv-play')
      expect(view.emitted('play-item')).toBeUndefined()
      await view.get('.hero-details').trigger('click')
      expect(view.emitted('navigate-to-item')[0][0]).toMatchObject({ guid: 'game-1' })
      expect(api.get).not.toHaveBeenCalled()
    } finally {
      view.unmount()
    }
  },
)
