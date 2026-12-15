import { beforeEach, it, expect, vi } from 'vitest'

const get = vi.fn()
vi.mock('src/boot/axios', () => ({ api: { get } }))
vi.mock('src/utils/desktopPlatform', () => ({ isDesktopApp: () => false, isAndroidApp: () => true }))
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
