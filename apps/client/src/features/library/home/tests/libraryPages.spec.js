import { expect, it } from 'vitest'
import { libraryPages } from '../libraryPages'

const settings = {
  availableLibrariesLoaded: true,
  availableLibraries: ['MOVIES', 'SHOWS', 'MUSIC', 'BOOKS', 'GAMES'].map((type) => ({
    type,
    enabled: type !== 'BOOKS',
  })),
}
const links = (allowed) => libraryPages(settings, allowed, (key) => key).map((page) => page.link)

it('matches catalog types to the effective library permissions from /auth/me', () => {
  expect(links(['movies'])).toEqual(['/movies'])
  expect(links(['series', 'books', 'music', 'games'])).toEqual(['/shows', '/music', '/games'])
})

it('distinguishes no library access from an absent restriction', () => {
  expect(links([])).toEqual([])
  expect(links(null)).toEqual(['/movies', '/shows', '/music', '/games'])
})
