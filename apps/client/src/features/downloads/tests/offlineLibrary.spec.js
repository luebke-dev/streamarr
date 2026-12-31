import { beforeEach, it, expect, vi } from 'vitest'
import { effectScope, ref } from 'vue'

const get = vi.fn()
const post = vi.fn()
vi.mock('src/shared/api/client', () => ({ api: { get, post } }))
vi.mock('src/platform/runtime', () => ({
  isDesktopApp: () => false,
  isAndroidApp: () => true,
}))
vi.mock('src/platform/authStorage', () => ({
  getRefreshToken: () => localStorage.getItem('token'),
  getConfiguredServerUrl: () => localStorage.getItem('server'),
}))
const { rememberDownload, checkDownloads, offlineItems, refreshDownloads } =
  await import('src/features/downloads/offlineLibrary')

function login(sub, exp = Date.now() / 1000 + 300) {
  localStorage.setItem('token', 'a.' + btoa(JSON.stringify({ type: 'refresh', sub, exp })) + '.b')
}
beforeEach(() => {
  localStorage.clear()
  login('a')
  get.mockResolvedValue({ data: { offline_download_limit: null } })
})

it('isolates file handles per server and user, and expires local access', async () => {
  expect(await checkDownloads()).toBe(true)
  rememberDownload('id', { media_title: 'Episode', download_url: 'secret', media_type: 'EPISODES' })
  expect(offlineItems()[0].title).toBe('Episode')
  expect(JSON.stringify(localStorage)).not.toContain('secret')
  login('b')
  expect(offlineItems()).toEqual([])
  login('a')
  localStorage.setItem('server', 'other')
  expect(offlineItems()).toEqual([])
  localStorage.removeItem('server')
  login('a', 1)
  expect(offlineItems()).toEqual([])
})

it('honours expiry, denial and missing permissions', async () => {
  await checkDownloads()
  rememberDownload('id', { expires_at: '2000-01-01' })
  expect(offlineItems()).toEqual([])
  rememberDownload('id', {})
  for (const limit of [0, undefined]) {
    get.mockResolvedValue({ data: { offline_download_limit: limit } })
    expect(await checkDownloads()).toBe(false)
    expect(offlineItems()).toEqual([])
    expect(() => rememberDownload('new', {})).toThrow()
  }
})

it('uses an existing download grant during DNS failure but fails closed on a rejection', async () => {
  get.mockRejectedValueOnce(new Error('DNS'))
  expect(await checkDownloads()).toBe(false)
  await checkDownloads()
  rememberDownload('id', { media_title: 'Local' })
  get.mockRejectedValueOnce(new Error('DNS'))
  expect(await checkDownloads()).toBe(true)
  expect(offlineItems()).toHaveLength(1)
  get.mockRejectedValueOnce({ response: { status: 403 } })
  expect(await checkDownloads()).toBe(false)
  expect(offlineItems()).toEqual([])
})

it('keeps book format and position with the authorized offline copy', async () => {
  const { rememberPosition, offlineItem } = await import('src/features/downloads/offlineLibrary')
  await checkDownloads()
  rememberDownload('story', { media_type: 'BOOKS', file_name: 'Story.EPUB' })
  const reading = { reading_cfi: 'epubcfi(/6/4)', progress_percentage: 31 }
  rememberPosition('story', offlineItem('story').key, reading)
  expect(offlineItem('story')).toMatchObject({ type: 'book', format: 'epub', reading })
  login('b')
  expect(offlineItem('story')).toBeUndefined()
})

it.each([false, true])('syncs offline marks unless the server is newer (%s)', async (newer) => {
  const { saveViewingHistory, syncOfflinePositions } =
    await import('src/features/playback/progress/historyApi')
  await checkDownloads()
  rememberDownload('story', { media_type: 'BOOKS', file_name: 'story.epub' })
  const mark = { position: 'epubcfi(/6/2)', label: 'Start' }
  const extra_data = JSON.stringify({ cfi: mark.position, marks: [mark] })
  post.mockReset().mockResolvedValue({ data: {} })
  const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  try {
    await saveViewingHistory({
      content_type: 'book',
      content_guid: 'story',
      progress_percentage: 12,
      extra_data,
    })
    expect(post).not.toHaveBeenCalled()
    online.mockReturnValue(true)
    const remote = {
      reading_cfi: 'epubcfi(/6/8)',
      last_watched_at: new Date(Date.now() + 60000).toISOString(),
    }
    get.mockResolvedValueOnce({ data: { items: newer ? [remote] : [] } })
    const { signal } = new AbortController()
    await syncOfflinePositions(signal)
    await syncOfflinePositions(signal)
    expect(post).toHaveBeenCalledTimes(newer ? 0 : 1)
    if (!newer) expect(post.mock.calls[0][1].extra_data).toEqual(extra_data)
    expect(offlineItems()[0].reading.reading_cfi).toBe(newer ? remote.reading_cfi : mark.position)
    expect(offlineItems()[0].reading.pending).toBeUndefined()
  } finally {
    online.mockRestore()
  }
})

it.each(['MOVIES', 'EPISODES'])(
  'resumes a downloaded %s in airplane mode without a request',
  async (media_type) => {
    const { getPlaybackResume } = await import('src/features/playback/progress/historyApi')
    await checkDownloads()
    rememberDownload('id', { media_type, file_guid: 'file', duration: 186 }, false, {
      media_item_guid: 'id',
      playback_position_seconds: 52,
      selected_audio_language: 'secret',
    })
    expect(
      await getPlaybackResume('id', offlineItems()[0].type, { localOnly: true }),
    ).toMatchObject({
      progress_seconds: 52,
    })
    expect(JSON.stringify(localStorage)).not.toContain('secret')
    login('b')
    expect(await getPlaybackResume('id', 'movie', { localOnly: true })).toBeNull()
    login('a')
    rememberDownload('id', { media_type, file_guid: 'other' })
    expect(await getPlaybackResume('id', 'movie', { localOnly: true })).toBeNull()
  },
)

it.each([false, true])(
  'syncs offline video once unless another device was newer (%s)',
  async (newer) => {
    const { getPlaybackResume } = await import('src/features/playback/progress/historyApi')
    const { syncOfflinePositions } = await import('src/features/playback/progress/historyApi')
    const { rememberVideoProgress } = await import('src/features/downloads/offlineLibrary')
    await checkDownloads()
    const key = rememberDownload('id', { media_type: 'MOVIES', duration: 186 })
    post.mockReset().mockResolvedValue({ data: {} })
    const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    try {
      expect(rememberVideoProgress('id', key, 64.8, 186, true)).toBe(true)
      expect((await getPlaybackResume('id', 'movie')).progress_seconds).toBe(64)
      expect(rememberVideoProgress('id', 'wrong-key', 31, 186, true)).toBe(false)
      expect(post).not.toHaveBeenCalled()
      online.mockReturnValue(true)
      const remote = {
        progress_seconds: 36,
        duration_seconds: 186,
        last_watched_at: new Date(Date.now() + (newer ? 60000 : -60000)).toISOString(),
      }
      get.mockResolvedValueOnce({ data: { items: [remote] } })
      const { signal } = new AbortController()
      await syncOfflinePositions(signal)
      await syncOfflinePositions(signal)
      expect(post).toHaveBeenCalledTimes(newer ? 0 : 1)
      if (!newer)
        expect(post.mock.calls[0][1]).toEqual({
          content_guid: 'id',
          content_type: 'movie',
          progress_seconds: 64,
          duration_seconds: 186,
        })
      const copy = await getPlaybackResume('id', 'movie', { localOnly: true })
      expect(copy.progress_seconds).toBe(newer ? 36 : 64)
      expect(copy.pending).toBeUndefined()
    } finally {
      online.mockRestore()
    }
  },
)

it('keeps unsynced video on a failed lookup and replays finished episodes from the start', async () => {
  const { getPlaybackResume } = await import('src/features/playback/progress/historyApi')
  const { syncOfflinePositions } = await import('src/features/playback/progress/historyApi')
  const { rememberVideoProgress } = await import('src/features/downloads/offlineLibrary')
  await checkDownloads()
  const key = rememberDownload('id', { media_type: 'EPISODES', duration: 186 })
  post.mockClear()
  rememberVideoProgress('id', key, 181, 186, true)
  expect((await getPlaybackResume('id', 'episode', { localOnly: true })).progress_seconds).toBe(0)
  get.mockRejectedValueOnce(new Error('offline'))
  await expect(syncOfflinePositions(new AbortController().signal)).rejects.toThrow('offline')
  expect(post).not.toHaveBeenCalled()
  expect(offlineItems()[0].playback.pending).toBeTruthy()
})

it('retains the final native position when the route has changed and the server is offline', async () => {
  const { useViewingProgress } = await import('src/features/playback/progress/useViewingProgress')
  await checkDownloads()
  const key = rememberDownload('id', { media_type: 'MOVIES', duration: 186 })
  const scope = effectScope()
  const progress = scope.run(() =>
    useViewingProgress({
      uuid: ref('next'),
      authStore: { serverUnavailable: true },
      downloadKey: ref(null),
      contentType: ref('movie'),
    }),
  )
  post.mockClear()
  try {
    const options = { eventName: 'stop', uuid: 'id', downloadKey: key }
    expect(await progress.updateProgress(73.8, 186, options)).toBe(true)
    expect(offlineItems()[0].playback).toMatchObject({
      progress_seconds: 73,
      pending: expect.any(String),
    })
    login('b')
    expect(await progress.updateProgress(88, 186, options)).toBe(false)
    login('a')
    expect(offlineItems()[0].playback.progress_seconds).toBe(73)
    expect(post).not.toHaveBeenCalled()
  } finally {
    scope.stop()
  }
})

it('leaves a fresh offline seek intact when the previous sync returns late', async () => {
  const { syncOfflinePositions } = await import('src/features/playback/progress/historyApi')
  const { rememberVideoProgress } = await import('src/features/downloads/offlineLibrary')
  await checkDownloads()
  const key = rememberDownload('id', { media_type: 'MOVIES', duration: 186 })
  rememberVideoProgress('id', key, 66, 186, true)
  get.mockResolvedValueOnce({ data: { items: [] } })
  post.mockImplementationOnce(async () => {
    rememberVideoProgress('id', key, 14, 186, true)
    return { data: {} }
  })
  await syncOfflinePositions(new AbortController().signal)
  expect(offlineItems()[0].playback).toMatchObject({
    progress_seconds: 14,
    pending: expect.any(String),
  })
})

it('keeps offline quality hints specific to the saved file and discards private fields', async () => {
  await checkDownloads()
  const item = { media_guid: 'id', file_guid: 'saved', media_type: 'MOVIES', status: 'ready' }
  const warning = { kind: 'cam', source_id: 'chosen', download: false }
  const remote = { ...item, quality_warning: { ...warning, path: 'secret' } }
  rememberDownload('id', remote)
  expect(offlineItems()[0].qualityWarning).toEqual(warning)
  expect(JSON.stringify(localStorage)).not.toContain('secret')
  const sync = (entry) =>
    refreshDownloads(
      {
        fetchManifest: async () => ({ device_guid: 'phone', items: [entry] }),
      },
      new Map(),
    )
  await sync({ ...item, file_guid: 'replacement', quality_warning: null })
  expect(offlineItems()[0].qualityWarning).toEqual(warning)
  await sync({ ...item, quality_warning: null })
  expect(offlineItems()[0].qualityWarning).toBeNull()
  await sync(remote)
  expect(offlineItems()[0].qualityWarning).toEqual(warning)
})
