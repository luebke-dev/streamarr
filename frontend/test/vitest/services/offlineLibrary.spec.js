import { beforeEach, it, expect, vi } from 'vitest'

const get = vi.fn()
const post = vi.fn()
vi.mock('src/boot/axios', () => ({ api: { get, post } }))
vi.mock('src/utils/desktopPlatform', () => ({
  isDesktopApp: () => false,
  isAndroidApp: () => true,
}))
vi.mock('src/utils/authStorage', () => ({
  getRefreshToken: () => localStorage.getItem('token'),
  getConfiguredServerUrl: () => localStorage.getItem('server'),
}))
const { rememberDownload, checkDownloads, offlineItems } = await import(
  'src/services/offlineLibrary'
)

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
  const { rememberBookPosition, offlineItem } = await import('src/services/offlineLibrary')
  await checkDownloads()
  rememberDownload('story', { media_type: 'BOOKS', file_name: 'Story.EPUB' })
  const reading = { reading_cfi: 'epubcfi(/6/4)', progress_percentage: 31 }
  rememberBookPosition('story', reading)
  expect(offlineItem('story')).toMatchObject({ type: 'book', format: 'epub', reading })
  login('b')
  expect(offlineItem('story')).toBeUndefined()
})

it.each([false, true])('syncs offline marks unless the server is newer (%s)', async (newer) => {
  const { saveViewingHistory, syncBookPositions } = await import(
    'src/services/mediaComponentsService'
  )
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
    await syncBookPositions(signal)
    await syncBookPositions(signal)
    expect(post).toHaveBeenCalledTimes(newer ? 0 : 1)
    if (!newer) expect(post.mock.calls[0][1].extra_data).toEqual(extra_data)
    expect(offlineItems()[0].reading.reading_cfi).toBe(newer ? remote.reading_cfi : mark.position)
    expect(offlineItems()[0].reading.pending).toBeUndefined()
  } finally {
    online.mockRestore()
  }
})
