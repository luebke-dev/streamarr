import { createApp } from 'vue'
import { expect, it, vi } from 'vitest'
import { resolveMediaSelection } from 'src/features/library/mediaService'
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
    expect(search.incompleteTypes.value).toEqual(['music'])
    const saved = search.snapshot()
    search.resume(saved, 'Moon', { media_type: 'SONGS' })
    api.post.mockResolvedValueOnce({ data: { hits: [local] } })
    await search.retrySearch()
    expect(api.post.mock.calls[1][1]).toEqual(api.post.mock.calls[0][1])
    expect(search.incompleteTypes.value).toEqual([])
    api.post.mockResolvedValueOnce({ data: { hits: [], partial: true, errors: ['tmdb_movies'] } })
    await search.performSearch('Film', { media_type: 'MOVIES' })
    expect(search.incompleteTypes.value).toEqual(['movies'])
  } finally {
    app.unmount()
  }
})

it('only opens the chosen artist once and ignores a pending result after leaving', async () => {
  const router = { push: vi.fn() }
  let search
  const app = createApp({
    setup() {
      search = useSearchAPI(router)
      return () => null
    },
  })
  app.mount(document.createElement('div'))
  const hit = { type: 'music', music_type: 'artist', musicbrainz_id: 'first' }
  let finish
  resolveMediaSelection.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const pending = search.navigateToResult(hit)
  expect(search.openingResult.value).toBe(hit)
  await search.navigateToResult(hit)
  expect(resolveMediaSelection).toHaveBeenCalledTimes(1)
  finish('one-artist')
  await pending
  expect(search.openingResult.value).toBeNull()
  expect(router.push).toHaveBeenCalledExactlyOnceWith('/media/one-artist')
  resolveMediaSelection.mockResolvedValueOnce('late-artist')
  const late = search.navigateToResult(hit)
  app.unmount()
  await late
  expect(router.push).toHaveBeenCalledTimes(1)
})

function mountedSearch() {
  let search
  const app = createApp({
    setup() {
      search = useSearchAPI({})
      return () => null
    },
  })
  app.mount(document.createElement('div'))
  return { search, app }
}

const playable = { id: 'song', title: 'Moon', music_type: 'track', type: 'music', source: 'local' }
const album = { musicbrainz_id: 'album', title: 'Moon', music_type: 'album', type: 'music' }
const waitingForAlbum = {
  hits: [playable],
  partial: true,
  errors: ['musicbrainz_album'],
  facets: { types: [{ key: 'music', doc_count: 1 }] },
}

it('tracks missed types independently and clears them after a successful retry', async () => {
  api.post.mockReset()
  const { search, app } = mountedSearch()
  try {
    api.post.mockResolvedValueOnce({
      data: {
        hits: [playable],
        partial: true,
        errors: ['openlibrary_books', 'musicbrainz_album', 'musicbrainz_artist'],
      },
    })
    await search.performSearch('Moon')
    expect(search.incompleteTypes.value).toEqual(['books', 'music'])
    expect(search.searchResults.value).toEqual([playable])
    const snapshot = search.snapshot()
    api.post.mockResolvedValueOnce({
      data: { hits: [], partial: true, errors: ['openlibrary_books'] },
    })
    await search.performSearch('Moon', { media_type: 'BOOKS' })
    expect(search.incompleteTypes.value).toEqual(['books'])
    search.resume(snapshot, 'Moon', {})
    expect(search.incompleteTypes.value).toEqual(['books', 'music'])
    api.post.mockResolvedValueOnce({ data: { hits: [] } })
    await search.retrySearch()
    expect(search.incompleteTypes.value).toEqual([])
  } finally {
    app.unmount()
  }
})

it('shows local music early and automatically adds only the missing album section once', async () => {
  vi.useFakeTimers()
  api.post.mockReset()
  const { search, app } = mountedSearch()
  try {
    let finish
    api.post
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finish = resolve
          }),
      )
      .mockResolvedValueOnce({ data: { hits: [playable] } })
      .mockResolvedValueOnce({ data: { hits: [album, album] } })
    const pending = search.performSearch('Moon', { media_type: 'MUSIC' })
    await vi.advanceTimersByTimeAsync(500)
    expect(api.post.mock.calls[1][1].availability).toBe('local')
    expect(search.searchResults.value).toEqual([playable])
    expect(search.loading.value).toBe(false)
    expect(search.loadingCatalog.value).toBe(true)
    finish({ data: waitingForAlbum })
    await pending
    await vi.advanceTimersByTimeAsync(4000)
    expect(api.post).toHaveBeenCalledTimes(3)
    expect(api.post.mock.calls[2][1].media_type).toBe('ALBUMS')
    expect(search.searchResults.value).toEqual([playable, album])
    expect(search.totalResults.value).toBe(2)
    expect(search.typeCounts.value.music).toBe(2)
    expect(search.incompleteTypes.value).toEqual([])
    expect(search.loadingCatalog.value).toBe(false)
  } finally {
    app.unmount()
    vi.useRealTimers()
  }
})

it('preserves local results after a failed retry and never repeats an opt-in on a general search', async () => {
  vi.useFakeTimers()
  api.post.mockReset()
  const { search, app } = mountedSearch()
  try {
    api.post
      .mockResolvedValueOnce({ data: waitingForAlbum })
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ data: waitingForAlbum })
    await search.performSearch('Moon', { media_type: 'MUSIC' })
    await vi.advanceTimersByTimeAsync(16000)
    expect(search.searchResults.value).toEqual([playable])
    expect(search.loadingCatalog.value).toBe(false)
    expect(search.incompleteTypes.value).toEqual(['music'])
    await search.performSearch('Moon')
    await vi.advanceTimersByTimeAsync(16000)
    expect(api.post).toHaveBeenCalledTimes(3)
  } finally {
    app.unmount()
    vi.useRealTimers()
  }
})

it.each(['replacement', 'unmount'])('discards late catalog results on %s', async (mode) => {
  vi.useFakeTimers()
  api.post.mockReset()
  const { search, app } = mountedSearch()
  try {
    let finish
    api.post
      .mockResolvedValueOnce({ data: waitingForAlbum })
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finish = resolve
          }),
      )
      .mockResolvedValueOnce({ data: { hits: [] } })
    await search.performSearch('Moon', { media_type: 'MUSIC' })
    await vi.advanceTimersByTimeAsync(3200)
    expect(api.post).toHaveBeenCalledTimes(2)
    if (mode === 'replacement') await search.performSearch('Elsewhere', { media_type: 'BOOKS' })
    else app.unmount()
    expect(api.post.mock.calls[1][2].signal.aborted).toBe(true)
    finish({ data: { hits: [album] } })
    await vi.advanceTimersByTimeAsync(16000)
    expect(search.searchResults.value).toEqual(mode === 'replacement' ? [] : [playable])
  } finally {
    if (mode === 'replacement') app.unmount()
    vi.useRealTimers()
  }
})
