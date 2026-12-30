import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useMediaAdminActions } from 'src/features/admin/media/useMediaAdminActions'
import { getMediaItem } from 'src/features/library/mediaApi'
import * as mediaService from 'src/features/library/mediaService'

vi.mock('src/features/library/mediaApi', () => ({ getMediaItem: vi.fn() }))
vi.mock('src/features/library/mediaService', () => ({
  searchMediaReleases: vi.fn(),
  deleteAllMediaReleases: vi.fn(),
  reprobeMediaFile: vi.fn(),
  downloadMediaRelease: vi.fn(),
  refreshMetadata: vi.fn(),
  reloadMediaItem: vi.fn(),
}))

let wrapper
function setup(isAdmin = true) {
  const mediaItem = ref({ guid: 'movie' })
  const onMetadataRefresh = vi.fn()
  const loadMediaItem = vi.fn()
  const releases = ref([])
  const files = ref([])
  let actions
  wrapper = mount({
    setup() {
      actions = useMediaAdminActions({
        mediaItem,
        loadMediaItem,
        releases,
        files,
        isSuperuser: ref(isAdmin),
        onMetadataRefresh,
      })
      return () => null
    },
  })
  return { actions, mediaItem, releases, files, onMetadataRefresh, loadMediaItem }
}

afterEach(() => {
  wrapper.unmount()
  vi.useRealTimers()
  vi.resetAllMocks()
})

it('cancels the delayed release lookup when the socket already reported results', async () => {
  vi.useFakeTimers()
  const { actions, releases } = setup()
  const results = Array.from({ length: 25 }, (_, guid) => ({ guid }))
  getMediaItem.mockResolvedValue({ releases: results })
  await actions.searchReleases()
  await actions.loadReleasesData()
  await vi.advanceTimersByTimeAsync(3000)
  expect(getMediaItem).toHaveBeenCalledTimes(1)
  expect(releases.value).toHaveLength(25)
})

it('ignores a late file update after navigating to a different title', async () => {
  const { actions, mediaItem, files } = setup()
  const request = Promise.withResolvers()
  getMediaItem.mockReturnValue(request.promise)
  const pending = actions.handleFilesUpdated()
  mediaItem.value = { guid: 'other' }
  request.resolve({ files: [{ guid: 'old' }] })
  await pending
  expect(files.value).toEqual([])
})

const artist = {
  guid: 'artist',
  media_type: 'ARTISTS',
  external_ids: [{ provider: 'musicbrainz_artist', external_id: 'known' }],
}
const updated = {
  ...artist,
  last_metadata_updated_at: 'new',
  extra_data: { release_groups: [{ title: 'Release' }] },
}

it('refreshes a missing discography once and cancels polling on a socket update', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem, onMetadataRefresh } = setup()
  mediaItem.value = artist
  await actions.ensureDiscography()
  await actions.ensureDiscography()
  expect(mediaService.refreshMetadata).toHaveBeenCalledTimes(1)
  mediaService.reloadMediaItem.mockResolvedValue(updated)
  await actions.reloadMetadata(true)
  await actions.ensureDiscography()
  await vi.advanceTimersByTimeAsync(100000)
  expect(mediaService.reloadMediaItem).toHaveBeenCalledTimes(1)
  expect(mediaService.refreshMetadata).toHaveBeenCalledTimes(1)
  expect(mediaItem.value).toEqual(updated)
  expect(actions.refreshingMetadata.value).toBe(false)
  expect(onMetadataRefresh).not.toHaveBeenCalled()
})

it('waits for the IGDB result, preserves play targets and ignores late reloads', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem, onMetadataRefresh, loadMediaItem } = setup()
  const game = { guid: 'game', media_type: 'GAMES', files: [{ guid: 'rom' }] }
  mediaItem.value = game
  await actions.refreshMetadata()
  await vi.advanceTimersByTimeAsync(2200)
  expect(loadMediaItem).not.toHaveBeenCalled()
  expect(actions.refreshingMetadata.value).toBe(true)
  mediaService.reloadMediaItem.mockResolvedValue({ ...game, files: [], description: 'Updated' })
  await actions.reloadMetadata(true)
  expect(onMetadataRefresh).toHaveBeenCalledExactlyOnceWith(true)
  expect(mediaItem.value.files).toEqual(game.files)
  expect(mediaItem.value.description).toBe('Updated')
  await vi.advanceTimersByTimeAsync(30000)
  expect(mediaService.reloadMediaItem).toHaveBeenCalledTimes(1)
})

it('keeps the displayed translation until the final language is ready, including long retries', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem, onMetadataRefresh } = setup()
  const before = { guid: 'game', description: 'Vorher', last_metadata_updated_at: 'before' }
  const during = {
    ...before,
    description: 'New source',
    last_metadata_updated_at: 'after',
    metadata_translation_status: 'pending',
  }
  mediaItem.value = before
  mediaService.reloadMediaItem.mockResolvedValue(during)
  await actions.refreshMetadata()
  await actions.reloadMetadata(true)
  await vi.advanceTimersByTimeAsync(185000)
  expect(mediaItem.value).toEqual(before)
  expect(actions.refreshingMetadata.value).toBe(true)
  expect(onMetadataRefresh).not.toHaveBeenCalled()
  mediaService.reloadMediaItem.mockRejectedValueOnce(new Error('offline'))
  await vi.advanceTimersByTimeAsync(30000)
  expect(actions.refreshingMetadata.value).toBe(true)
  expect(onMetadataRefresh).not.toHaveBeenCalled()
  const after = { ...during, description: 'Danach', metadata_translation_status: null }
  mediaService.reloadMediaItem.mockResolvedValue(after)
  // The final websocket message was lost.
  await vi.advanceTimersByTimeAsync(30000)
  expect(mediaItem.value.description).toBe('Danach')
  expect(actions.refreshingMetadata.value).toBe(false)
  await actions.reloadMetadata(true)
  expect(onMetadataRefresh).toHaveBeenCalledExactlyOnceWith(true)
})

it.each(['socket', 'fallback'])('reports a failed translation once via %s', async (transport) => {
  vi.useFakeTimers()
  const { actions, mediaItem, onMetadataRefresh } = setup()
  mediaItem.value.description = 'Bestehender Text'
  mediaService.reloadMediaItem.mockResolvedValue({
    guid: 'movie',
    description: 'Source',
    last_metadata_updated_at: 'now',
    metadata_translation_status: 'failed',
  })
  await actions.refreshMetadata()
  if (transport === 'socket') await actions.reloadMetadata(false, true)
  await vi.advanceTimersByTimeAsync(100000)
  expect(actions.refreshingMetadata.value).toBe(false)
  expect(mediaItem.value.description).toBe('Bestehender Text')
  expect(onMetadataRefresh).toHaveBeenCalledExactlyOnceWith(false, 'translation')
})

it('does not request a metadata write without admin access', async () => {
  const { mediaItem, actions } = setup(false)
  mediaItem.value = artist
  await actions.ensureDiscography()
  await actions.refreshMetadata()
  expect(mediaService.refreshMetadata).not.toHaveBeenCalled()
})

it('recovers a missed artist update and reports the manual refresh only once', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem, onMetadataRefresh } = setup()
  mediaItem.value = artist
  mediaService.reloadMediaItem.mockResolvedValueOnce(artist).mockResolvedValue(updated)
  await actions.refreshMetadata()
  await vi.advanceTimersByTimeAsync(5000)
  expect(onMetadataRefresh).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(100000)
  expect(onMetadataRefresh).toHaveBeenCalledExactlyOnceWith(true)
  expect(mediaService.reloadMediaItem).toHaveBeenCalledTimes(2)
  expect(mediaItem.value).toEqual(updated)
})

it('leaves the current discography intact if the worker has no trustworthy results', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem, onMetadataRefresh } = setup()
  mediaItem.value = updated
  await actions.refreshMetadata()
  await actions.reloadMetadata(false)
  await vi.advanceTimersByTimeAsync(100000)
  expect(onMetadataRefresh).toHaveBeenCalledExactlyOnceWith(false)
  expect(mediaService.reloadMediaItem).not.toHaveBeenCalled()
  expect(mediaItem.value).toEqual(updated)
})

it('does not remove the next title’s releases after a late admin response', async () => {
  const { actions, mediaItem, releases } = setup()
  const pending = Promise.withResolvers()
  mediaService.deleteAllMediaReleases.mockReturnValue(pending.promise)
  const task = actions.deleteAllReleases()
  actions.clearAdminTimers()
  mediaItem.value = { guid: 'next' }
  releases.value = [{ guid: 'new' }]
  pending.resolve()
  await task
  expect(releases.value).toEqual([{ guid: 'new' }])
})

it('does not schedule old file jobs after returning to the same title', async () => {
  vi.useFakeTimers()
  const { actions, loadMediaItem } = setup()
  const pending = Promise.withResolvers()
  mediaService.reprobeMediaFile.mockReturnValueOnce(pending.promise)
  const task = actions.reprobeFile({ guid: 'file' })
  actions.clearAdminTimers()
  expect(actions.reprobingFileId.value).toBeNull()
  pending.resolve()
  await task
  await vi.advanceTimersByTimeAsync(5000)
  expect(loadMediaItem).not.toHaveBeenCalled()
  await actions.reprobeFile({ guid: 'file' })
  await vi.advanceTimersByTimeAsync(3000)
  expect(loadMediaItem).toHaveBeenCalledTimes(1)
})

it('only starts an admin release download once while it is pending', async () => {
  const { actions } = setup()
  const pending = Promise.withResolvers()
  const release = { guid: 'download', links: ['local'] }
  mediaService.downloadMediaRelease.mockReturnValue(pending.promise)
  const first = actions.downloadRelease(release)
  const second = actions.downloadRelease(release)
  pending.resolve()
  await Promise.all([first, second])
  expect(mediaService.downloadMediaRelease).toHaveBeenCalledExactlyOnceWith('movie', 'download')
  expect(actions.downloadingReleaseId.value).toBeNull()
})

it('upgrades untyped MusicBrainz suggestions once and leaves classified groups alone', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem } = setup()
  const release = { title: 'Release', musicbrainz_id: 'a', release_type: 'Album' }
  const profile = { ...artist, extra_data: { release_groups: [release] } }
  mediaItem.value = profile
  await actions.ensureDiscography()
  expect(mediaService.refreshMetadata).toHaveBeenCalledTimes(1)
  mediaService.reloadMediaItem.mockResolvedValue({
    ...profile,
    extra_data: { release_groups: [{ ...release, secondary_types: [] }] },
  })
  await actions.reloadMetadata(true)
  await actions.ensureDiscography()
  expect(mediaService.refreshMetadata).toHaveBeenCalledTimes(1)
})
