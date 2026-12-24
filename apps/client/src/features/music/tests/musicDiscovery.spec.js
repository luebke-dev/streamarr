import { createApp } from 'vue'
import { expect, it, vi } from 'vitest'
import { useSearchAPI } from 'src/features/search/useSearchAPI'

const api = vi.hoisted(() => ({ get: vi.fn().mockResolvedValue({ data: {} }), post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('quasar', () => ({ useQuasar: () => ({ notify: vi.fn() }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('src/shared/api/useWebSocket', () => ({
  useWebSocket: () => ({ subscribe: vi.fn(), unsubscribe: vi.fn() }),
}))
vi.mock('src/features/library/mediaService', () => ({ resolveMediaSelection: vi.fn() }))

it('keeps playable hits while a music source is busy and retries only the current search', async () => {
  let search
  const app = createApp({
    setup() {
      search = useSearchAPI({})
      return () => null
    },
  })
  app.mount(document.createElement('div'))
  try {
    const local = { id: 'song', title: 'Moon', type: 'music', music_type: 'track', source: 'local' }
    api.post.mockResolvedValueOnce({
      data: { hits: [local], partial: true, errors: ['musicbrainz_track'] },
    })
    await search.performSearch('Moon', { media_type: 'SONGS' })
    expect(search.searchResults.value).toEqual([local])
    expect(search.incompleteMusic.value).toBe(true)
    const saved = search.snapshot()
    search.resume(saved, 'Moon', { media_type: 'SONGS' })
    api.post.mockResolvedValueOnce({ data: { hits: [local] } })
    await search.retrySearch()
    expect(api.post.mock.calls[1][1]).toEqual(api.post.mock.calls[0][1])
    expect(search.incompleteMusic.value).toBe(false)
    api.post.mockResolvedValueOnce({ data: { hits: [], partial: true, errors: ['tmdb_movies'] } })
    await search.performSearch('Film', { media_type: 'MOVIES' })
    expect(search.incompleteMusic.value).toBe(false)
  } finally {
    app.unmount()
  }
})
