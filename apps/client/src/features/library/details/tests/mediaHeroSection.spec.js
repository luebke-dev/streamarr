import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import MediaHeroSection from 'src/features/library/details/MediaHeroSection.vue'

vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('src/features/library/artwork/ArtworkImage.vue', () => ({
  default: { props: ['src'], template: '<img :src="src">' },
}))

it('keeps the title when a logo fails and uses a new logo after navigation', async () => {
  const view = mount(MediaHeroSection, { props: { title: 'Movie', logoPath: '/movie.png' } })
  expect(view.get('h1 img').attributes('alt')).toBe('Movie')
  await view.get('h1 img').trigger('error')
  expect(view.get('h1').text()).toBe('Movie')
  await view.setProps({ title: 'Series', logoPath: '/series.webp' })
  expect(decodeURIComponent(view.get('h1 img').attributes('src'))).toContain('/w500/series.webp')
  expect(view.get('h1 img').attributes('alt')).toBe('Series')
  await view.setProps({ logoPath: null })
  expect(view.get('h1').text()).toBe('Series')
  view.unmount()
})

it('keeps a game cover separate from the wide hero on small screens', async () => {
  const wrapper = mount(MediaHeroSection, {
    props: { title: 'Game', game: true, posterUrl: '/poster.jpg', backdropUrl: '/wide.jpg' },
  })
  expect(wrapper.get('.portrait-hero .hero-cover img').attributes('src')).toBe('/poster.jpg')
  expect(Number(wrapper.get('.hero-cover img').attributes('ratio'))).toBe(2 / 3)
  expect(wrapper.get('.hero-art').attributes('src')).toBe('/wide.jpg')
  expect(Number(wrapper.get('.hero-art').attributes('ratio'))).toBe(16 / 9)
  await wrapper.setProps({ backdropUrl: null })
  expect(wrapper.find('.portrait-hero .hero-cover').exists()).toBe(true)
  expect(wrapper.find('.hero-art').exists()).toBe(false)
  await wrapper.setProps({ game: false })
  expect(wrapper.classes()).not.toContain('portrait-hero')
  expect(wrapper.get('.hero-cover img').attributes('src')).toBe('/poster.jpg')
  await wrapper.setProps({ music: true })
  expect(Number(wrapper.get('.hero-cover img').attributes('ratio'))).toBe(1)
  wrapper.unmount()
})

it.each([null, '/icons/favicon-128x128.png'])(
  'skips missing game art (%s) without moving the title',
  (posterUrl) => {
    const wrapper = mount(MediaHeroSection, {
      props: { title: 'Game', game: true, posterUrl, backdropUrl: '/wide.jpg' },
    })
    expect(wrapper.classes()).not.toContain('portrait-hero')
    expect(wrapper.find('.hero-cover').exists()).toBe(false)
    expect(wrapper.get('h1').text()).toBe('Game')
    wrapper.unmount()
  },
)

it('recovers both season images independently and resets on a different series', async () => {
  const wrapper = mount(MediaHeroSection, {
    props: {
      title: 'Season 2',
      seasonShow: { poster_path: '/series.jpg', backdrop_path: '/wide.jpg' },
      posterUrl: '/api/overlays/serve/a?target=POSTER',
      backdropUrl: '/api/overlays/serve/a?target=BACKDROP',
    },
  })
  const poster = wrapper.get('.portrait-hero .media-poster-large')
  const backdrop = wrapper.get('.hero-art')
  expect(poster.attributes('src')).toContain('target=POSTER')
  await backdrop.trigger('error')
  expect(decodeURIComponent(backdrop.attributes('src'))).toContain('/w1280/wide.jpg')
  expect(poster.attributes('src')).toContain('target=POSTER')
  await poster.trigger('error')
  expect(decodeURIComponent(poster.attributes('src'))).toContain('/w780/series.jpg')
  await wrapper.setProps({ posterUrl: '/api/overlays/serve/b?target=POSTER' })
  expect(poster.attributes('src')).toContain('/serve/b')
})

it('keeps the game preview independent of the artwork and restores the backdrop when it ends', async () => {
  const live = { session_id: 'play', preview_ticket: 'preview-1', preview: 'Zm9v' }
  const view = mount(MediaHeroSection, {
    props: {
      title: 'game',
      game: true,
      gamePreview: live,
      posterUrl: '/game.jpg',
      backdropUrl: '/wide.jpg',
    },
    global: {
      stubs: { LiveGamePreview: { props: ['ticket', 'sessionId'], template: '<canvas />' } },
    },
  })
  const surface = () => view.get('.hero-surface')
  const canvas = surface().get('canvas').element
  expect(surface().get('.hero-art').attributes('src')).toBe('data:image/jpeg;base64,Zm9v')
  expect(view.get('.hero-cover img').attributes('src')).toBe('/game.jpg')
  await view.setProps({ gamePreview: { ...live, preview: 'YmFy', preview_ticket: 'new' } })
  expect(surface().get('canvas').element).toBe(canvas)
  await surface().get('.hero-art').trigger('error')
  expect(surface().get('.hero-art').attributes('src')).toBe('/wide.jpg')
  expect(surface().get('canvas').element).toBe(canvas)
  await view.setProps({ gamePreview: null })
  expect(surface().get('.hero-art').attributes('src')).toBe('/wide.jpg')
  expect(view.find('canvas').exists()).toBe(false)
  await view.setProps({ gamePreview: live, game: false })
  expect(view.find('canvas').exists()).toBe(false)
  await view.setProps({ game: true, gamePreview: { ...live, preview: null }, backdropUrl: null })
  expect(surface().get('canvas').exists()).toBe(true)
  view.unmount()
})
