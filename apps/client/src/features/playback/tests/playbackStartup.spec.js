import { expect, it, vi } from 'vitest'
import { computed, effectScope, ref } from 'vue'
import { playbackMetadata, usePlaybackBootstrap } from 'src/features/playback/usePlaybackBootstrap'
import { useMediaCastPlayback } from 'src/features/remote-control/useMediaCastPlayback'
import { getMediaAvailability } from 'src/features/library/mediaService'
import { getMediaItem, getMediaSummary } from 'src/features/library/mediaApi'
vi.mock('src/features/library/mediaService', () => ({ getMediaAvailability: vi.fn() }))
vi.mock('src/features/library/mediaApi', () => ({
  getMediaItem: vi.fn(),
  getMediaSummary: vi.fn(),
}))

it('opens an EPUB from its detail page with the same book route as a reading list', () => {
  const mediaType = ref('BOOKS')
  const playback = useMediaCastPlayback({ typeFlags: { mediaType } })
  expect(playback.getPlayType()).toBe('book')
  expect(playback.getPlayTypeForItem({})).toBe('book')
  mediaType.value = 'MOVIES'
  expect(playback.getPlayTypeForItem({ media_type: 'BOOKS' })).toBe('book')
  expect(playback.getPlayType()).toBe('movie')
})

it('loads resume and track data in parallel and does not wait for favorites', async () => {
  const metadata = Promise.withResolvers()
  const tracks = Promise.withResolvers()
  const favorite = Promise.withResolvers()
  getMediaItem.mockReturnValue(metadata.promise)
  const startPlayback = vi.fn()
  const loadViewingHistory = vi.fn()
  const loadSavedTrackPreferences = vi.fn(() => tracks.promise)
  const contentInfo = ref()
  const { checkContent } = usePlaybackBootstrap({
    uuid: ref('a'),
    contentType: ref('episode'),
    contentInfo,
    videoDuration: ref(),
    status: ref(),
    loading: ref(),
    errorMessage: ref(),
    checkEpisodeNavigation: vi.fn(),
    checkPlaylistNavigation: vi.fn(),
    loadFavoriteStatus: () => favorite.promise,
    loadViewingHistory,
    loadSavedTrackPreferences,
    startPlayback,
  })
  const ready = checkContent()
  expect(loadViewingHistory).toHaveBeenCalledOnce()
  expect(loadSavedTrackPreferences).toHaveBeenCalledOnce()
  const { onPreview, ...options } = getMediaItem.mock.calls[0][1]
  onPreview({ title: 'Cached', poster_path: 'cover.jpg' })
  expect(contentInfo.value.title).toBe('Cached')
  expect(startPlayback).not.toHaveBeenCalled()
  metadata.resolve({ title: 'Fresh', files: [{}] })
  await Promise.resolve()
  expect(contentInfo.value.title).toBe('Fresh')
  expect(startPlayback).not.toHaveBeenCalled()
  tracks.resolve()
  await ready
  expect(startPlayback).toHaveBeenCalledOnce()
  favorite.resolve()
  await playbackMetadata('b')
  expect(getMediaItem.mock.calls[1]).toEqual(['b', options])
})

it('ignores late cache and server responses after the player has closed', async () => {
  const pending = Promise.withResolvers()
  getMediaItem.mockReturnValueOnce(pending.promise)
  const scope = effectScope()
  const contentInfo = ref()
  const startPlayback = vi.fn()
  const { checkContent } = scope.run(() =>
    usePlaybackBootstrap({
      uuid: ref('film'),
      contentType: ref('movie'),
      contentInfo,
      status: ref(),
      loading: ref(),
      errorMessage: ref(),
      loadViewingHistory: vi.fn(),
      checkEpisodeNavigation: vi.fn(),
      checkPlaylistNavigation: vi.fn(),
      loadFavoriteStatus: vi.fn(),
      startPlayback,
    }),
  )
  const request = checkContent()
  scope.stop()
  getMediaItem.mock.lastCall[1].onPreview({ title: 'Cached' })
  pending.resolve({ title: 'Late' })
  await request
  expect(contentInfo.value).toBeUndefined()
  expect(startPlayback).not.toHaveBeenCalled()
})

it.each(['episode', 'book'])(
  'starts the requested %s while old metadata is pending',
  async (type) => {
    const uuid = ref('a')
    const contentInfo = ref()
    const status = ref('ready')
    const first = Promise.withResolvers()
    const loadFavoriteStatus = vi.fn()
    getMediaItem
      .mockReset()
      .mockReturnValueOnce(first.promise)
      .mockResolvedValueOnce({ title: 'Second', files: [{}] })
    const startPlayback = vi.fn()
    const { checkContent } = usePlaybackBootstrap({
      uuid,
      contentInfo,
      status,
      contentType: ref(type),
      loading: ref(),
      errorMessage: ref(),
      videoDuration: ref(),
      loadViewingHistory: vi.fn(),
      checkEpisodeNavigation: vi.fn(),
      checkPlaylistNavigation: vi.fn(),
      loadFavoriteStatus,
      startPlayback,
    })
    const stale = checkContent()
    await checkContent()
    uuid.value = 'b'
    await checkContent()
    getMediaItem.mock.calls[0][1].onPreview({ title: 'Stale' })
    first.reject(new Error('previous request timed out'))
    await stale
    expect(getMediaItem).toHaveBeenCalledTimes(2)
    expect(contentInfo.value.title).toBe('Second')
    expect(startPlayback).toHaveBeenCalledOnce()
    expect(status.value).toBe('ready')
    expect(loadFavoriteStatus).toHaveBeenCalledTimes(type === 'book' ? 0 : 1)
  },
)

it.each([true, false])('only prompts for resolution on new games (joining=%s)', async (joining) => {
  getMediaSummary.mockResolvedValueOnce({ title: 'Game' })
  const status = ref('idle')
  const loading = ref(false)
  const launchGameStream = vi.fn()
  const fetchGamePlatforms = vi.fn().mockResolvedValue([{ platform: 'PC' }])
  const { checkContent } = usePlaybackBootstrap({
    uuid: ref('id'),
    contentType: ref('game'),
    contentInfo: ref(),
    status,
    loading,
    errorMessage: ref(),
    joiningGame: () => joining,
    fetchGamePlatforms,
    launchGameStream,
  })
  await checkContent()
  expect(launchGameStream).toHaveBeenCalledTimes(joining ? 1 : 0)
  expect(fetchGamePlatforms).toHaveBeenCalledTimes(joining ? 0 : 1)
  if (!joining) {
    expect(status.value).toBe('game-platform-select')
    expect(loading.value).toBe(false)
  }
})

async function remoteLaunch(platforms, saved, requested) {
  getMediaSummary.mockResolvedValueOnce({ title: 'Installed game' })
  const status = ref('idle')
  const selectedResolution = ref()
  const launchGameStream = vi.fn()
  const { checkContent } = usePlaybackBootstrap({
    uuid: ref('id'),
    contentType: ref('game'),
    contentInfo: ref(),
    status,
    loading: ref(),
    errorMessage: ref(),
    remoteGame: () => ({ resolution: requested }),
    selectedResolution,
    fetchGamePlatforms: async () => {
      selectedResolution.value = saved
      return platforms
    },
    launchGameStream,
  })
  await checkContent()
  return { launchGameStream, status: status.value, resolution: selectedResolution.value }
}

it.each([
  [[], [null]],
  [
    [
      { platform: 'pc', downloaded: true },
      { platform: 'n64', downloaded: false },
    ],
    ['pc'],
  ],
  [[{ platform: 'pc', downloaded: false }], []],
  [
    [
      { platform: 'nes', downloaded: true },
      { platform: 'pc', downloaded: true },
    ],
    [],
  ],
  [null, []],
])(
  'uses a one-shot resolution only for an unambiguous remote launch (%j)',
  async (platforms, expected) => {
    const { launchGameStream, resolution, status } = await remoteLaunch(
      platforms,
      '1920x1080',
      '2560x1440',
    )
    expect(launchGameStream.mock.calls.flat()).toEqual(expected)
    expect(resolution).toBe(expected.length ? '2560x1440' : '1920x1080')
    if (!expected.length) expect(status).toBe('game-platform-select')
  },
)

it.each([
  ['side-by-side', 'auto', 'side-by-side'],
  ['side-by-side', '5120x1440', '5120x1440'],
  ['1920x1080', 'auto', 'auto'],
  ['auto', 'side-by-side', 'side-by-side'],
])(
  'uses the saved %s layout for an automatic launch unless overridden by %s',
  async (saved, requested, expected) => {
    const { launchGameStream, resolution } = await remoteLaunch(
      [{ platform: 'pc', downloaded: true }],
      saved,
      requested,
    )
    expect(launchGameStream).toHaveBeenCalledWith('pc')
    expect(resolution).toBe(expected)
  },
)

it('initiates acquisition once for a downloadable episode without files', async () => {
  const startPlayback = vi.fn()
  const startDownloadPolling = vi.fn()
  getMediaItem.mockResolvedValue({ files: [], availability: 'downloadable' })
  const { checkContent } = usePlaybackBootstrap({
    uuid: ref('episode'),
    contentType: ref('episode'),
    contentInfo: ref(),
    videoDuration: ref(),
    status: ref(),
    loading: ref(),
    errorMessage: ref(),
    checkEpisodeNavigation: vi.fn(),
    checkPlaylistNavigation: vi.fn(),
    loadFavoriteStatus: vi.fn(),
    loadViewingHistory: vi.fn(),
    startPlayback,
    startDownloadPolling,
  })
  await Promise.all([checkContent(), checkContent()])
  expect(startPlayback).toHaveBeenCalledOnce()
  expect(startDownloadPolling).not.toHaveBeenCalled()
})

it.each(['searching', 'request', 'unavailable', 'setup_required'])(
  'checks a bare game shortcut and goes back to details for %s instead of starting Steam',
  async (availability) => {
    getMediaSummary.mockResolvedValueOnce({ title: 'Catalog game', media_type: 'GAMES' })
    getMediaAvailability.mockResolvedValueOnce({ status: availability })
    const replace = vi.fn()
    const launchGameStream = vi.fn()
    const { checkContent } = usePlaybackBootstrap({
      uuid: ref('id'),
      contentType: ref('game'),
      contentInfo: ref(),
      status: ref('idle'),
      loading: ref(false),
      errorMessage: ref(),
      router: { replace },
      fetchGamePlatforms: async () => [],
      launchGameStream,
    })
    await checkContent()
    expect(replace).toHaveBeenCalledWith('/media/id')
    expect(launchGameStream).not.toHaveBeenCalled()
  },
)

it.each([true, false])(
  'keeps a remote video start when metadata identifies an episode (cached=%s)',
  async (cached) => {
    const contentInfo = ref()
    const contentType = computed(() =>
      contentInfo.value?.media_type === 'EPISODES' ? 'episode' : 'movie',
    )
    const startPlayback = vi.fn()
    const episode = { media_type: 'EPISODES', title: 'Pilot', files: [{}] }
    getMediaItem.mockReset().mockImplementationOnce(async (_id, { onPreview }) => {
      if (cached) onPreview({ ...episode, title: 'Cached' })
      return episode
    })
    const { checkContent } = usePlaybackBootstrap({
      uuid: ref('first'),
      contentInfo,
      contentType,
      status: ref(),
      loading: ref(),
      errorMessage: ref(),
      videoDuration: ref(),
      loadViewingHistory: vi.fn(),
      checkEpisodeNavigation: vi.fn(),
      checkPlaylistNavigation: vi.fn(),
      loadFavoriteStatus: vi.fn(),
      startPlayback,
    })
    await checkContent()
    expect(contentType.value).toBe('episode')
    expect(contentInfo.value.title).toBe('Pilot')
    expect(startPlayback).toHaveBeenCalledOnce()
  },
)
