import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useMediaAdminActions } from 'src/features/admin/media/useMediaAdminActions'
import { getMediaItem } from 'src/features/library/mediaApi'
import * as mediaService from 'src/features/library/mediaService'

vi.mock('src/features/library/mediaApi', () => ({ getMediaItem: vi.fn() }))
vi.mock('src/features/library/mediaService', () => ({
  searchMediaReleases: vi.fn(),
  refreshMetadata: vi.fn(),
  reloadMediaItem: vi.fn(),
}))

let wrapper
function setup(isAdmin = true) {
  const mediaItem = ref({ guid: 'movie' })
  const onDiscographyRefresh = vi.fn()
  const releases = ref([])
  const files = ref([])
  let actions
  wrapper = mount({
    setup() {
      actions = useMediaAdminActions({
        mediaItem,
        releases,
        files,
        isSuperuser: ref(isAdmin),
        onDiscographyRefresh,
      })
      return () => null
    },
  })
  return { actions, mediaItem, releases, files, onDiscographyRefresh }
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
  external_ids: [{ provider: 'spotify', external_id: 'known' }],
}
const updated = {
  ...artist,
  last_metadata_updated_at: 'new',
  extra_data: { release_groups: [{ title: 'Release' }] },
}

it('refreshes a missing discography once and cancels polling on a socket update', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem, onDiscographyRefresh } = setup()
  mediaItem.value = artist
  await actions.ensureDiscography()
  await actions.ensureDiscography()
  expect(mediaService.refreshMetadata).toHaveBeenCalledTimes(1)
  mediaService.reloadMediaItem.mockResolvedValue(updated)
  await actions.reloadArtist(true)
  await actions.ensureDiscography()
  await vi.advanceTimersByTimeAsync(100000)
  expect(mediaService.reloadMediaItem).toHaveBeenCalledTimes(1)
  expect(mediaService.refreshMetadata).toHaveBeenCalledTimes(1)
  expect(mediaItem.value).toEqual(updated)
  expect(actions.refreshingMetadata.value).toBe(false)
  expect(onDiscographyRefresh).not.toHaveBeenCalled()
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
  const { actions, mediaItem, onDiscographyRefresh } = setup()
  mediaItem.value = artist
  mediaService.reloadMediaItem.mockResolvedValueOnce(artist).mockResolvedValue(updated)
  await actions.refreshMetadata()
  await vi.advanceTimersByTimeAsync(5000)
  expect(onDiscographyRefresh).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(100000)
  expect(onDiscographyRefresh).toHaveBeenCalledExactlyOnceWith(true)
  expect(mediaService.reloadMediaItem).toHaveBeenCalledTimes(2)
  expect(mediaItem.value).toEqual(updated)
})

it('leaves the current discography intact if the worker has no trustworthy results', async () => {
  vi.useFakeTimers()
  const { actions, mediaItem, onDiscographyRefresh } = setup()
  mediaItem.value = updated
  await actions.refreshMetadata()
  await actions.reloadArtist(false)
  await vi.advanceTimersByTimeAsync(100000)
  expect(onDiscographyRefresh).toHaveBeenCalledExactlyOnceWith(false)
  expect(mediaService.reloadMediaItem).not.toHaveBeenCalled()
  expect(mediaItem.value).toEqual(updated)
})
