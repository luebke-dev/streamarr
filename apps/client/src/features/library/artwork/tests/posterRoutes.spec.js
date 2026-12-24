import { describe, expect, it, vi } from 'vitest'
import { getMediaImageUrl } from 'src/shared/composables/useMediaFormatters'
import { useMediaHelpers } from 'src/features/library/details/useMediaHelpers'
import { useMediaTypeMapping } from 'src/features/library/useMediaTypeMapping'
import { historyPosterUrl, overlayServeUrl } from 'src/shared/utils/posterUrls'

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

describe('poster overlays', () => {
  const local = { id: 'movie-id', type: 'movies', source: 'local', poster_path: '/film.jpg' }
  const route = '/api/overlays/serve/movie-id?target=POSTER'
  it('resolves search, local lists, favorites and details to one media item', () => {
    expect(useMediaTypeMapping().getPosterUrl(local)).toBe(route)
    expect(getMediaImageUrl({ guid: local.id, type: 'movie', poster_path: '/film.jpg' })).toBe(
      route,
    )
    expect(
      useMediaHelpers().getPosterUrl({
        guid: 'favorite',
        media_item_guid: local.id,
        media_type: 'MOVIES',
        poster_url: '/film.jpg',
      }),
    ).toBe(route)
    expect(overlayServeUrl({ ...local, source: 'tmdb', in_library: true, updated_at: 'a b' })).toBe(
      route + '&v=a%20b',
    )
  })
  it('keeps external results, other media and anonymous provider IDs off the local endpoint', () => {
    expect(overlayServeUrl({ ...local, source: 'tmdb', id: 321 })).toBeNull()
    expect(overlayServeUrl({ guid: 'g', media_type: 'GAMES' })).toBeNull()
    expect(overlayServeUrl({ guid: 'e', media_type: 'EPISODES' })).toBeNull()
    expect(useMediaTypeMapping().getPosterUrl({ ...local, id: null })).toContain('film.jpg')
  })
  it('targets a show for an episode poster and keeps wide backgrounds separate', () => {
    expect(
      historyPosterUrl({
        show_guid: 'series',
        media_item: { guid: 'episode', media_type: 'EPISODES' },
      }),
    ).toBe('/api/overlays/serve/series?target=POSTER')
    expect(getMediaImageUrl({ ...local, backdrop_path: '/wide.jpg' })).toBe(
      route.replace('POSTER', 'BACKDROP'),
    )
    expect(
      useMediaTypeMapping().getPosterUrl({
        ...local,
        poster_path: null,
        backdrop_path: '/wide.jpg',
      }),
    ).toBe(route.replace('POSTER', 'BACKDROP'))
  })
})
