import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const files = new Set()
const manifest = new Map()
const listeners = new Set()
const store = {
  fetchManifest: vi.fn(),
  requestOfflineSync: vi.fn(),
  updateOfflineItem: vi.fn(async () => ({})),
  findManifestItem: vi.fn((id) => manifest.get(id)),
}
const start = vi.fn()
const allow = vi.fn()
const content = vi.fn()
const post = vi.fn()
vi.mock('src/shared/api/client', () => ({ api: { get: vi.fn(), post } }))
vi.mock('src/features/downloads/offline', () => ({ useOfflineStore: () => store }))
vi.mock('src/shared/session/accountPermissions', () => ({ accountPermissions: allow }))
vi.mock('src/platform/runtime', () => ({ isDesktopApp: () => false, isAndroidApp: () => true }))
vi.mock('src/platform/authStorage', () => ({
  getRefreshToken: () => localStorage.getItem('login'),
  getConfiguredServerUrl: () => localStorage.getItem('server'),
}))
vi.mock('src/platform/nativeOffline', () => ({
  canDownloadNatively: () => true,
  canPrefetch: () => false,
  listNativeDownloads: async () => [...files].map((mediaGuid) => ({ mediaGuid, bytes: 42 })),
  localPlaybackUrl: async (key) => (files.has(key) ? 'file://storage/' + key : null),
  localContentUrl: content,
  startNativeDownload: start,
  removeNativeDownload: vi.fn(),
  onNativeDownloadEvent(fn) {
    listeners.add(fn)
    return () => listeners.delete(fn)
  },
}))
vi.mock('src/shared/api/apiCacheStorage', () => ({
  catalogEntry: vi.fn(),
  offlineCover: vi.fn(async () => new Blob()),
  saveOfflineCover: vi.fn(),
}))

const { localQueue, offlineMusicGroups, savedMusicGroup, saveMusicGroup, musicTransfer } =
  await import('../offlineMusic')
const { offlineItems, offlineScope, offlineItem } = await import('../../downloads/offlineLibrary')
const { localSongSource } = await import('../localSongSource')
const { saveViewingHistory, syncOfflinePositions } =
  await import('../../playback/progress/historyApi')
const { resolveAudioUrl } = await import('../audioSource')

const login = (user) =>
  localStorage.setItem(
    'login',
    'a.' +
      btoa(JSON.stringify({ type: 'refresh', sub: user, exp: Date.now() / 1000 + 3600 })) +
      '.b',
  )
const setOnline = (onLine) => vi.stubGlobal('navigator', { ...navigator, onLine })
const collection = (ids = ['s1', 's2', 's1']) => ({
  id: 'list',
  title: 'Example',
  kind: 'playlist',
  tracks: ids.map((guid) => ({
    guid,
    title: 'Song ' + guid,
    albumGuid: 'album',
    artist: 'Band',
    artistGuid: 'band',
    albumArt: 'sensitive',
  })),
})

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  login('a')
  localStorage.setItem('server', 'https://library.test')
  setOnline(true)
  allow.mockResolvedValue({ offline_download_limit: null })
  files.clear()
  manifest.clear()
  content.mockResolvedValue('blob:authorized-local-audio')
  store.requestOfflineSync.mockImplementation(async (ids) => {
    for (const guid of ids)
      manifest.set(guid, {
        media_type: 'SONGS',
        status: 'queued',
        file_guid: 'file-' + guid,
        file_name: 'song.flac',
        media_guid: guid,
        media_title: 'Song ' + guid,
        replay_gain: { track_db: -6 },
        download_url: 'https://library.test/sensitive/' + guid,
      })
  })
  start.mockImplementation(async ({ mediaGuid }) => {
    files.add(mediaGuid)
    for (const send of listeners) send('download:done', { mediaGuid, bytes: 1024 })
  })
})
afterEach(() => {
  expect(listeners.size).toBe(0)
  expect(musicTransfer.id).toBeNull()
  vi.unstubAllGlobals()
})

it('shares song files across albums and playlists without losing duplicate slots, even offline', async () => {
  expect(await saveMusicGroup(collection())).toMatchObject({ done: 2, total: 2, failed: 0 })
  expect(store.requestOfflineSync).toHaveBeenCalledWith(['s1', 's2'])
  expect(store.fetchManifest).toHaveBeenCalledOnce()
  expect(start).toHaveBeenCalledTimes(2)
  await saveMusicGroup({ ...collection(['s2', 's3']), id: 'album', kind: 'album' })
  expect(store.requestOfflineSync).toHaveBeenLastCalledWith(['s3'])
  expect(start).toHaveBeenCalledTimes(3)
  expect(offlineItems()).toHaveLength(3)
  expect(JSON.stringify(localStorage)).not.toContain('sensitive')
  setOnline(false)
  const groups = offlineMusicGroups(offlineItems())
  expect(groups).toHaveLength(2)
  const tracks = localQueue(groups.find((g) => g.id === 'list'))
  expect(tracks.map((track) => track.guid)).toEqual(['s1', 's2', 's1'])
  expect(tracks[0]).toMatchObject({
    artist: 'Band',
    title: 'Song s1',
    deviceOnly: true,
    replayGain: { track_db: -6 },
  })
  expect(await savedMusicGroup('list')).toBe(true)
  expect(await resolveAudioUrl({ _loadId: 1 }, tracks[0], 1)).toBe('blob:authorized-local-audio')
  expect(content).toHaveBeenCalledWith(offlineItem('s1').key, expect.any(String), 'audio/flac')
  expect(post).not.toHaveBeenCalled()
  files.clear()
  expect(await resolveAudioUrl({ _loadId: 1 }, tracks[0], 1)).toBeNull()
  expect(post).not.toHaveBeenCalled()
})

it('respects disabled downloads and an owner changing between the manifest and the first transfer', async () => {
  allow.mockResolvedValueOnce({ offline_download_limit: 0 })
  await expect(saveMusicGroup(collection())).rejects.toThrow()
  expect(store.requestOfflineSync).not.toHaveBeenCalled()
  store.fetchManifest.mockImplementationOnce(async () => login('b'))
  await saveMusicGroup(collection())
  expect(start).not.toHaveBeenCalled()
  expect(offlineItems()).toEqual([])
})

it('does not save a group title when the server refuses its first sync', async () => {
  store.requestOfflineSync.mockRejectedValueOnce(new Error('forbidden'))
  await expect(saveMusicGroup(collection())).rejects.toThrow('forbidden')
  expect(localStorage.getItem(offlineScope() + ':music-groups')).toBeNull()
  expect(start).not.toHaveBeenCalled()
})

it('keeps already saved data when interrupted, retries only missing files and skips revoked access', async () => {
  start.mockImplementationOnce(async ({ mediaGuid }) => {
    musicTransfer.stopping = true
    files.add(mediaGuid)
    for (const send of listeners) send('download:done', { mediaGuid, bytes: 1 })
  })
  const partial = await saveMusicGroup(collection())
  expect(partial.done).toBe(1)
  expect(await savedMusicGroup('list')).toBe(false)
  expect(store.updateOfflineItem).toHaveBeenCalledWith('s2', { status: 'removed' })
  expect((await saveMusicGroup(collection())).done).toBe(2)
  expect(store.requestOfflineSync).toHaveBeenLastCalledWith(['s2'])
  manifest.delete('s2')
  expect(await localSongSource('s2')).toBeNull()
  expect(content).not.toHaveBeenCalled()
  const scope = offlineScope()
  login('b')
  expect(offlineScope()).not.toBe(scope)
  expect(offlineMusicGroups(offlineItems())).toEqual([])
  expect(await localSongSource('s1')).toBeNull()
})

it('reports a missing manifest entry and does not fetch another source', async () => {
  store.fetchManifest.mockImplementationOnce(async () => manifest.delete('s2'))
  expect(await saveMusicGroup(collection())).toMatchObject({ done: 1, failed: 1 })
  expect(store.updateOfflineItem).toHaveBeenCalledWith('s2', { status: 'failed' })
  expect(start).toHaveBeenCalledOnce()
  expect(post).not.toHaveBeenCalled()
})

it('keeps the original music listen ID on offline progress sync', async () => {
  await saveMusicGroup(collection())
  setOnline(false)
  const request = {
    content_type: 'music',
    song_guid: 's1',
    progress_seconds: 43,
    duration_seconds: 80,
    playback_id: crypto.randomUUID(),
    from_start: true,
  }
  await saveViewingHistory(request)
  expect(post).not.toHaveBeenCalled()
  expect(offlineItem('s1').playback).toMatchObject({ progress_seconds: 43 })
  setOnline(true)
  const { api } = await import('src/shared/api/client')
  api.get.mockResolvedValue({ data: { items: [] } })
  post.mockResolvedValue({ data: {} })
  await syncOfflinePositions(new AbortController().signal)
  expect(post).toHaveBeenCalledWith(
    '/api/viewing-history',
    expect.objectContaining(request),
    expect.anything(),
  )
  expect(offlineItem('s1').playback.pending).toBeUndefined()
})
