import { beforeEach, afterEach, it, expect, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import {
  getMediaItem,
  getMediaItemChildren,
  getShowHierarchy,
  invalidateChildren,
} from 'src/features/library/mediaApi'
import { getPersonCredits } from 'src/features/library/people/personApi'
import { getShowResume } from 'src/features/playback/progress/historyApi'
import { refreshMetadata } from 'src/features/library/mediaService'

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), user: null, server: '' }))
vi.mock('src/shared/api/client', () => ({ api: { get: mocks.get, post: mocks.post } }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => mocks }))
vi.mock('src/platform/authStorage', () => ({ getConfiguredServerUrl: () => mocks.server }))

beforeEach(async () => {
  await invalidateApiCache(() => true)
  mocks.user = { guid: 'one', ui_language: 'de-DE' }
  mocks.server = 'https://one.example'
  mocks.get.mockReset().mockResolvedValue({ data: { title: 'Old', guid: 'show' } })
  mocks.post.mockReset().mockResolvedValue({ data: {} })
})
afterEach(() => vi.useRealTimers())

it('keeps metadata separate per user, language and server and skips guest storage', async () => {
  await getShowHierarchy('show')
  await getShowHierarchy('show')
  expect(mocks.get).toHaveBeenCalledTimes(1)
  mocks.user.ui_language = 'en-US'
  await getShowHierarchy('show')
  mocks.user.guid = 'two'
  await getShowHierarchy('show')
  mocks.server = 'https://two.example'
  await getShowHierarchy('show')
  mocks.user = null
  await getShowHierarchy('show')
  await getShowHierarchy('show')
  expect(mocks.get).toHaveBeenCalledTimes(6)
})

it('shares in-flight reads and invalidates hierarchies after a metadata update', async () => {
  await Promise.all([getShowHierarchy('show'), getShowHierarchy('show')])
  expect(mocks.get).toHaveBeenCalledTimes(1)
  await refreshMetadata('episode')
  await getShowHierarchy('show')
  expect(mocks.get).toHaveBeenCalledTimes(2)
})

it('never revives a pending response after invalidation or removes the new request', async () => {
  let finish
  mocks.get.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const pending = cachedApiGet('/api/media/1')
  await flushPromises()
  await invalidateApiCache('/api/media/1')
  mocks.get.mockResolvedValue({ data: { title: 'Fresh' } })
  await cachedApiGet('/api/media/1')
  finish({ data: { title: 'Old' } })
  await pending
  expect((await cachedApiGet('/api/media/1')).data.title).toBe('Fresh')
})

it('shows only display fields from cache while checking current files and releases', async () => {
  const onPreview = vi.fn()
  mocks.get.mockResolvedValueOnce({
    data: {
      guid: 'show',
      title: 'Old',
      files: [1],
      releases: [2],
      availability_status: 'available',
    },
  })
  await getMediaItem('show', { onPreview })
  expect(onPreview).not.toHaveBeenCalled()
  mocks.get.mockResolvedValue({ data: { title: 'Fresh', files: [] } })
  const fresh = await getMediaItem('show', { onPreview })
  const [preview] = onPreview.mock.calls[0]
  expect(preview.title).toBe('Old')
  for (const name of ['files', 'releases', 'availability_status'])
    expect(preview).not.toHaveProperty(name)
  expect(fresh).toEqual({ title: 'Fresh', files: [] })
})

it('retains the game cover and the wide screenshot separately in the loading preview', async () => {
  const onPreview = vi.fn()
  const game = { media_type: 'GAMES', cover_url: '/game.jpg', backdrop_path: '/wide.jpg' }
  mocks.get.mockResolvedValue({ data: game })
  await getMediaItem('game')
  await getMediaItem('game', { onPreview })
  expect(onPreview).toHaveBeenCalledWith(
    expect.objectContaining({
      media_type: 'GAMES',
      poster_path: '/game.jpg',
      backdrop_path: '/wide.jpg',
    }),
  )
})

it('refreshes old credits in the background but always requests live resume state', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  await getPersonCredits('p')
  vi.advanceTimersByTime(301000)
  mocks.get.mockResolvedValue({ data: { title: 'New' } })
  expect((await getPersonCredits('p')).title).toBe('Old')
  await flushPromises()
  expect((await getPersonCredits('p')).title).toBe('New')
  await getShowResume('s')
  await getShowResume('s')
  expect(mocks.get).toHaveBeenCalledTimes(4)
})

it('suppresses late UI refreshes only for invalidated resources', async () => {
  const onRefresh = vi.fn()
  const keep = vi.fn()
  let finish
  const wait = new Promise((resolve) => {
    finish = resolve
  })
  mocks.get.mockReturnValue(wait)
  const pending = [
    cachedApiGet('/api/media/1', {}, { onRefresh }),
    cachedApiGet('/api/favorites', {}, { onRefresh }),
    cachedApiGet('/api/persons/a', {}, { onRefresh: keep }),
  ]
  await flushPromises()
  await invalidateApiCache(['/api/media/1', '/api/favorites'])
  finish({ data: { title: 'Old' } })
  await Promise.all(pending)
  expect(onRefresh).not.toHaveBeenCalled()
  expect(keep).toHaveBeenCalledTimes(1)
})

it('revalidates empty music children during imports without dropping the offline copy', async () => {
  mocks.get.mockResolvedValueOnce({ data: [] })
  expect(await getMediaItemChildren('artist')).toEqual([])
  const update = vi.fn()
  const albums = [{ guid: 'album' }]
  mocks.get.mockResolvedValueOnce({ data: albums })
  await getMediaItemChildren('artist', true, update)
  await flushPromises()
  expect(update).toHaveBeenCalledWith(albums)
  expect(await getMediaItemChildren('artist')).toEqual(albums)
  expect(mocks.get).toHaveBeenCalledTimes(2)
})

it('ignores a delayed response for an invalidated artist and keeps unrelated albums cached', async () => {
  const update = vi.fn()
  let complete
  mocks.get.mockResolvedValueOnce({ data: [{ guid: 'track' }] })
  await getMediaItemChildren('album')
  mocks.get.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        complete = resolve
      }),
  )
  const first = getMediaItemChildren('artist', true, update)
  await flushPromises()
  await invalidateChildren('artist')
  mocks.get.mockResolvedValueOnce({ data: [{ guid: 'new' }] })
  await getMediaItemChildren('artist', true, update)
  complete({ data: [] })
  await first
  expect(update).toHaveBeenCalledTimes(1)
  expect(update).toHaveBeenCalledWith([{ guid: 'new' }])
  expect(await getMediaItemChildren('album')).toEqual([{ guid: 'track' }])
  expect(mocks.get).toHaveBeenCalledTimes(3)
})

it('reuses prepared episode details once within the same playback scope', async () => {
  const { playbackMetadata } = await import('src/features/playback/usePlaybackBootstrap')
  mocks.get.mockResolvedValue({ data: { guid: 'b', files: [{ guid: 'file' }] } })
  await playbackMetadata('b', true)
  expect((await playbackMetadata('b')).files).toHaveLength(1)
  expect(mocks.get).toHaveBeenCalledOnce()
  await playbackMetadata('b')
  expect(mocks.get).toHaveBeenCalledTimes(2)
  await playbackMetadata('b', true)
  mocks.user.guid = 'other'
  await playbackMetadata('b')
  expect(mocks.get).toHaveBeenCalledTimes(4)
})

it('expires preparation and rechecks missing files', async () => {
  const { playbackMetadata } = await import('src/features/playback/usePlaybackBootstrap')
  vi.useFakeTimers()
  mocks.get.mockResolvedValueOnce({ data: { guid: 'b', files: [1] } })
  await playbackMetadata('b', true)
  vi.advanceTimersByTime(41000)
  await playbackMetadata('b')
  await playbackMetadata('c', true)
  await playbackMetadata('c')
  expect(mocks.get).toHaveBeenCalledTimes(4)
})

it('paints home from cache before layout or preferences return and isolates the editor', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  const { loadPageSections } = await import('src/features/library/home/homeSections')
  const layout = vi.fn()
  const preferences = vi.fn()
  mocks.get.mockImplementation(async (url) => ({
    data: url.includes('/page-layouts/') ? { guid: 'old' } : { custom: { hidden: ['a'] } },
  }))
  await loadPageSections(false, layout, preferences)
  await flushPromises()
  vi.advanceTimersByTime(31_000)
  layout.mockClear()
  preferences.mockClear()
  let finish
  mocks.get.mockImplementation((url) => new Promise((resolve) => {
    if (url.includes('/page-layouts/')) finish = resolve
  }))
  await loadPageSections(false, layout, preferences)
  expect(layout).toHaveBeenCalledWith({ guid: 'old' })
  expect(preferences).toHaveBeenCalledWith({ hidden: ['a'] })
  finish({ data: { guid: 'new' } })
  await flushPromises()
  expect(layout).toHaveBeenLastCalledWith({ guid: 'new' })
  mocks.get.mockResolvedValue({ data: { guid: 'admin' } })
  layout.mockClear()
  await loadPageSections(true, layout, preferences)
  expect(layout).toHaveBeenCalledExactlyOnceWith({ guid: 'admin' })
})

it('joins route preparation and reuses a fresh library without loading home preferences', async () => {
  const { loadPageSections, preparePageLayout } = await import('src/features/library/home/homeSections')
  const layout = vi.fn()
  const preferences = vi.fn()
  mocks.get.mockResolvedValue({ data: { catalog_empty: true } })
  preparePageLayout(true, 'movies')
  await loadPageSections(true, vi.fn(), preferences, 'MOVIES')
  await loadPageSections(true, layout, preferences, 'MOVIES')
  expect(mocks.get).toHaveBeenCalledExactlyOnceWith(
    '/api/page-layouts/media-type/movies/rendered',
    { params: { include_empty: true } },
  )
  expect(layout).toHaveBeenCalledExactlyOnceWith({ catalog_empty: true })
  expect(preferences).not.toHaveBeenCalled()
  mocks.get.mockResolvedValue({ data: { catalog_empty: false } })
  await loadPageSections(true, layout, preferences, 'MOVIES', true)
  await flushPromises()
  expect(mocks.get).toHaveBeenCalledTimes(2)
  expect(layout).toHaveBeenLastCalledWith({ catalog_empty: false })
})

it('draws stale rows during a warmup and waits to prepare the next library until refreshed', async () => {
  const { loadPageSections, preparePageLayout } = await import('src/features/library/home/homeSections')
  vi.useFakeTimers({ toFake: ['Date'] })
  const draw = vi.fn()
  const open = () => loadPageSections(false, draw, vi.fn(), 'MOVIES')
  mocks.get.mockResolvedValueOnce({ data: { guid: 'old' } })
  await open()
  draw.mockClear()
  vi.advanceTimersByTime(31_000)
  let finish
  mocks.get.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
  const next = vi.fn()
  const warmup = preparePageLayout(false, 'movies').then(next)
  await open()
  expect(draw).toHaveBeenCalledExactlyOnceWith({ guid: 'old' })
  expect(next).not.toHaveBeenCalled()
  finish({ data: { guid: 'new' } })
  await warmup
  expect(next).toHaveBeenCalledOnce()
  expect(draw).toHaveBeenLastCalledWith({ guid: 'new' })
  expect(mocks.get).toHaveBeenCalledTimes(2)
})

it('validates unchanged rows without rebuilding them or sharing their tag across accounts', async () => {
  const { loadPageSections } = await import('src/features/library/home/homeSections')
  vi.useFakeTimers({ toFake: ['Date'] })
  const first = { sections: [{ guid: 'row' }] }
  mocks.get.mockResolvedValueOnce({ data: first, headers: { etag: '"original"' } })
  const draw = vi.fn()
  const open = () => loadPageSections(false, draw, vi.fn(), 'GAMES')
  await open()
  draw.mockClear()
  vi.advanceTimersByTime(31_000)
  mocks.get.mockResolvedValueOnce({ status: 304, data: '' })
  await open()
  await flushPromises()
  const config = mocks.get.mock.calls[1][1]
  expect(config.headers).toEqual({ 'If-None-Match': '"original"' })
  expect(config.validateStatus(304)).toBe(true)
  expect(config.validateStatus(403)).toBe(false)
  expect(draw).toHaveBeenCalledExactlyOnceWith(first)
  await open()
  expect(mocks.get).toHaveBeenCalledTimes(2)
  mocks.user.guid = 'different'
  mocks.get.mockResolvedValueOnce({ data: { sections: [] } })
  await open()
  expect(mocks.get.mock.calls[2][1].headers).toBeUndefined()
  expect(draw).toHaveBeenLastCalledWith({ sections: [] })
})

it('retains the last home when offline without sharing it with another account', async () => {
  const { loadPageSections } = await import('src/features/library/home/homeSections')
  const layout = vi.fn()
  await loadPageSections(false, layout, vi.fn())
  layout.mockClear()
  mocks.get.mockRejectedValue(new Error('offline'))
  await loadPageSections(false, layout, vi.fn())
  expect(layout).toHaveBeenCalledExactlyOnceWith({ title: 'Old', guid: 'show' })
  mocks.user.guid = 'another'
  layout.mockClear()
  await expect(loadPageSections(false, layout, vi.fn())).rejects.toThrow('offline')
  expect(layout).not.toHaveBeenCalled()
})
