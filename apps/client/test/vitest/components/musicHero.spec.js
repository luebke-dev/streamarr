import { mount } from '@vue/test-utils'
import { QBtn, QIcon } from 'quasar'
import { expect, it, vi } from 'vitest'
import MusicHero from 'src/components/sections/MusicHero.vue'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('boot/axios', () => ({ api: {} }))

it('offers only music filters in the library and leaves search to the main navigation', () => {
  const view = mount(MusicHero, {
    props: { items: [] },
    global: { components: { QBtn, QIcon } },
  })
  const filters = view.get('nav').findAllComponents(QBtn)
  expect(filters.map((button) => button.props('to'))).toEqual([
    { path: '/search', query: { media_type: 'ALBUMS' } },
    { path: '/search', query: { media_type: 'ARTISTS' } },
    { path: '/search', query: { media_type: 'SONGS' } },
    { path: '/search', query: { media_type: 'MUSIC', is_favorite: 'true' } },
  ])
  view.unmount()
})
