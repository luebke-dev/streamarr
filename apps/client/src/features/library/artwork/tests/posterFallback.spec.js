import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { libraryColor } from 'src/shared/utils/libraryColors'
import PosterCard from '../PosterCard.vue'

vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: null }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
enableAutoUnmount(afterEach)

function render(props) {
  return mount(PosterCard, {
    props: { title: 'Untitled', ...props },
    global: { stubs: { ArtworkImage: true } },
  })
}
const color = (card) =>
  card.get('.artwork-fallback').element.style.getPropertyValue('--cover-color')

it.each(['game', 'movie', 'show'])('fills the portrait card with the %s cover', (type) => {
  const card = render({ type, imageUrl: '/cover.jpg' })
  expect(card.classes()).not.toContain('poster-card--square')
  expect(card.getComponent({ name: 'ArtworkImage' }).attributes('fit')).toBe('cover')
})

it.each([
  ['movie', { media_type: 'MOVIES' }, 'movies'],
  ['show', { item_type: 'EPISODES' }, 'shows'],
  ['game', { type: 'games' }, 'games'],
  ['artist', { media_type: 'ARTISTS' }, 'music'],
  ['album', { type: 'albums' }, 'music'],
  ['song', { music_type: 'track' }, 'music'],
  ['book', { media_type: 'BOOKS' }, 'books'],
  ['book', { media_type: 'AUDIOBOOKS' }, 'audiobooks'],
  ['book', { media_item: { media_type: 'AUDIOBOOK_CHAPTERS' } }, 'audiobooks'],
  ['book', { type: 'book', is_audiobook: true }, 'audiobooks'],
])('uses the account palette for %s artwork (%j)', async (type, media, library) => {
  const card = render({ type, media })
  expect(color(card)).toBe(libraryColor(library))
  await card.setProps({ title: 'Another title', imageUrl: '/icons/favicon-128x128.png' })
  expect(color(card)).toBe(libraryColor(library))
})

it('colors failed images and removes the fallback when a new cover is available', async () => {
  const card = render({ type: 'game', imageUrl: '/broken.jpg' })
  expect(card.find('.artwork-fallback').exists()).toBe(false)
  card.getComponent({ name: 'ArtworkImage' }).vm.$emit('error')
  await card.vm.$nextTick()
  expect(color(card)).toBe(libraryColor('games'))
  await card.setProps({ imageUrl: '/cover.jpg' })
  expect(card.find('.artwork-fallback').exists()).toBe(false)
})
