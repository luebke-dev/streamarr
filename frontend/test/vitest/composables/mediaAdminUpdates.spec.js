import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useMediaAdminActions } from 'src/composables/useMediaAdminActions'
import * as mediaService from 'src/services/mediaService'

vi.mock('src/services/mediaService', () => ({
  searchMediaReleases: vi.fn(),
  loadMediaItem: vi.fn(),
}))

let wrapper
function setup() {
  const mediaItem = ref({ guid: 'movie' })
  const releases = ref([])
  const files = ref([])
  let actions
  wrapper = mount({
    setup() {
      actions = useMediaAdminActions({ mediaItem, releases, files, isSuperuser: ref(true) })
      return () => null
    },
  })
  return { actions, mediaItem, releases, files }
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
  mediaService.loadMediaItem.mockResolvedValue({ releases: results })
  await actions.searchReleases()
  await actions.loadReleasesData()
  await vi.advanceTimersByTimeAsync(3000)
  expect(mediaService.loadMediaItem).toHaveBeenCalledTimes(1)
  expect(releases.value).toHaveLength(25)
})

it('ignores a late file update after navigating to a different title', async () => {
  const { actions, mediaItem, files } = setup()
  const request = Promise.withResolvers()
  mediaService.loadMediaItem.mockReturnValue(request.promise)
  const pending = actions.handleFilesUpdated()
  mediaItem.value = { guid: 'other' }
  request.resolve({ files: [{ guid: 'old' }] })
  await pending
  expect(files.value).toEqual([])
})
