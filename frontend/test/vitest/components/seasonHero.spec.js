import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import MediaHeroSection from 'src/components/MediaHeroSection.vue'

vi.mock('src/components/ArtworkImage.vue', () => ({
  default: { props: ['src'], template: '<img :src="src">' },
}))

it('recovers both season images independently and resets on a different series', async () => {
  const wrapper = mount(MediaHeroSection, {
    props: {
      title: 'Season 2',
      seasonShow: { poster_path: '/series.jpg', backdrop_path: '/wide.jpg' },
      posterUrl: '/api/overlays/serve/a?target=POSTER',
      backdropUrl: '/api/overlays/serve/a?target=BACKDROP',
    },
  })
  const poster = wrapper.get('.media-poster-large')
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
