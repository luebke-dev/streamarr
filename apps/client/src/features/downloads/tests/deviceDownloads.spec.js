import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import {
  checkDownloads,
  forgetDownload,
  offlineScope,
  refreshDownloads,
  rememberDownload,
} from '../offlineLibrary'
import { deviceCopy, startDeviceDownloads, storedDownloads } from '../deviceDownloads'

const mocks = vi.hoisted(() => ({
  platform: 'android',
  server: 'one',
  owner: 'first',
  permissions: vi.fn(),
  files: vi.fn(),
  catalog: vi.fn(),
  listen: vi.fn(),
  unsubscribe: vi.fn(),
}))
vi.mock('src/shared/api/client', () => ({ api: {} }))
vi.mock('src/platform/runtime', () => ({
  isDesktopApp: () => mocks.platform === 'desktop',
  isAndroidApp: () => mocks.platform === 'android',
}))
vi.mock('src/platform/desktop/desktopConnection', () => ({
  desktopOfflineOwner: () => mocks.owner,
}))
vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => mocks.server,
  getRefreshToken: () =>
    'a.' +
    btoa(JSON.stringify({ type: 'refresh', sub: mocks.owner, exp: Date.now() / 1000 + 300 })) +
    '.b',
}))
vi.mock('src/shared/session/accountPermissions', () => ({ accountPermissions: mocks.permissions }))
vi.mock('src/shared/api/apiCacheStorage', () => ({
  catalogEntry: mocks.catalog,
  offlineCover: vi.fn(),
  saveOfflineCover: vi.fn(),
}))
vi.mock('src/platform/nativeOffline', () => ({
  listNativeDownloads: mocks.files,
  onNativeDownloadEvent: mocks.listen,
}))

let stop
let emit
let files
function save(id, type, options = {}) {
  const key = rememberDownload(
    id,
    { media_type: type, expires_at: options.expires },
    false,
    null,
    options,
  )
  files.push({ mediaGuid: key, bytes: 42 })
  return key
}

beforeEach(async () => {
  localStorage.clear()
  vi.resetAllMocks()
  Object.assign(mocks, { platform: 'android', owner: 'first', server: 'one' })
  mocks.permissions.mockResolvedValue({ offline_download_limit: null })
  files = []
  mocks.files.mockResolvedValue(files)
  mocks.listen.mockImplementation((fn) => {
    emit = fn
    return mocks.unsubscribe
  })
  stop = null
  await checkDownloads()
})
afterEach(() => {
  stop?.()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it.each(['android', 'desktop'])(
  'shares one inventory on %s and accepts only complete authorized files',
  async (platform) => {
    mocks.platform = platform
    await checkDownloads()
    save('movie', 'MOVIES')
    save('book', 'BOOKS')
    save('expired', 'MOVIES', { expires: '2000-01-01' })
    save('zero', 'MOVIES')
    files.at(-1).bytes = 0
    files.push({ mediaGuid: 'not-this-account', bytes: 42 })
    const pending = save('loading', 'MOVIES')
    files.pop()
    stop = startDeviceDownloads()
    await flushPromises()
    for (let i = 0; i < 100; ++i) {
      expect(deviceCopy('movie')).toBe('complete')
      expect(deviceCopy('book')).toBe('complete')
    }
    expect(mocks.files).toHaveBeenCalledTimes(1)
    for (const id of ['expired', 'zero', 'loading', 'not-this-account'])
      expect(deviceCopy(id)).toBeNull()
    files.push({ mediaGuid: pending, bytes: 84 })
    emit('download:done')
    await flushPromises()
    expect(deviceCopy('loading')).toBe('complete')
    forgetDownload('movie')
    await flushPromises()
    expect(deviceCopy('movie')).toBeNull()
    expect(deviceCopy('book')).toBe('complete')
    mocks.server = 'other'
    expect(deviceCopy('book')).toBeNull()
    mocks.server = 'one'
    mocks.owner = 'other'
    expect(deviceCopy('book')).toBeNull()
  },
)

it('counts songs, direct episodes and season episodes without duplicating files or treating unknown totals as complete', async () => {
  localStorage.setItem(offlineScope() + ':catalog', 'catalog')
  mocks.catalog.mockImplementation(async (_, guid) => ({
    guid,
    parent_guid: { e1: 'season', e2: 'season', season: 'show', e3: 'show' }[guid],
  }))
  save('e1', 'EPISODES')
  save('e2', 'EPISODES')
  save('e3', 'EPISODES')
  save('song', 'SONGS', { albumGuid: 'album', artistGuid: 'artist' })
  files.push(files.at(-1))
  stop = startDeviceDownloads()
  await flushPromises()
  expect(deviceCopy('e1')).toBe('complete')
  expect(deviceCopy('show', 4)).toBe('partial')
  expect(deviceCopy('show', 3)).toBe('complete')
  expect(deviceCopy('season', 2)).toBe('complete')
  expect(deviceCopy('album', 1)).toBe('complete')
  expect(deviceCopy('artist', 4)).toBe('partial')
  expect(deviceCopy('album')).toBe('partial')
  expect(mocks.catalog.mock.calls.filter(([, guid]) => guid === 'season')).toHaveLength(1)
})

it('withdraws expired, deauthorized and missing copies while posters remain mounted', async () => {
  vi.useFakeTimers()
  save('expires', 'MOVIES', { expires: new Date(Date.now() + 500).toISOString() })
  save('removed', 'MOVIES')
  save('blocked', 'MOVIES')
  save('denied', 'MOVIES')
  stop = startDeviceDownloads()
  await vi.advanceTimersByTimeAsync(0)
  expect(deviceCopy('expires')).toBe('complete')
  await vi.advanceTimersByTimeAsync(501)
  expect(deviceCopy('expires')).toBeNull()
  const store = {
    fetchManifest: vi.fn(async () => ({
      device_guid: 'device',
      items: [
        { media_guid: 'removed', status: 'ready' },
        { media_guid: 'denied', status: 'ready' },
      ],
    })),
  }
  await refreshDownloads(store, new Map())
  await vi.advanceTimersByTimeAsync(0)
  expect(deviceCopy('blocked')).toBeNull()
  expect(deviceCopy('removed')).toBe('complete')
  files.splice(1, 1)
  document.dispatchEvent(new Event('visibilitychange'))
  await vi.advanceTimersByTimeAsync(0)
  expect(deviceCopy('removed')).toBeNull()
  expect(deviceCopy('denied')).toBe('complete')
  mocks.permissions.mockResolvedValue({ offline_download_limit: 0 })
  await checkDownloads()
  await vi.advanceTimersByTimeAsync(0)
  expect(deviceCopy('denied')).toBeNull()
})

it('drops late native file results on logout and does no native work on web', async () => {
  save('one', 'MOVIES')
  const { promise, resolve } = Promise.withResolvers()
  mocks.files.mockReturnValueOnce(promise)
  const dispose = startDeviceDownloads()
  await flushPromises()
  expect(mocks.files).toHaveBeenCalledTimes(1)
  dispose()
  resolve(files)
  await flushPromises()
  expect(mocks.unsubscribe).toHaveBeenCalledOnce()
  expect(deviceCopy('one')).toBeNull()
  mocks.platform = 'web'
  expect(startDeviceDownloads()).toBeUndefined()
  expect(await storedDownloads()).toEqual([])
  expect(mocks.files).toHaveBeenCalledTimes(1)
  expect(mocks.listen).toHaveBeenCalledTimes(1)
})
