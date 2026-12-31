import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import { useDetailData } from '../useDetailData'
import {
  getMediaItem,
  getMediaSummary,
  getMediaItemChildren,
  invalidateChildren,
} from '../../mediaApi'
import {
  getMediaAvailability,
  getMediaDownloads,
  getMediaUserData,
  reloadMediaItem,
} from '../../mediaService'

const socket = vi.hoisted(() => ({
  subscribe: vi.fn(),
  unsubscribe: vi.fn(),
  onReconnected: vi.fn(),
  detach: vi.fn(),
}))
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => socket }))
vi.mock('src/features/library/mediaApi', async (original) => ({
  ...(await original()),
  getMediaItem: vi.fn(),
  getMediaSummary: vi.fn(),
  getMediaItemChildren: vi.fn(),
  invalidateChildren: vi.fn(),
}))
vi.mock('src/features/library/mediaService', () => ({
  getMediaAvailability: vi.fn(),
  getMediaDownloads: vi.fn(),
  getMediaUserData: vi.fn(),
  reloadMediaItem: vi.fn(),
}))

let wrapper
function setup(id, isAdmin = false, selectDefault) {
  const guid = ref(id)
  let detail
  wrapper = mount({
    setup() {
      detail = useDetailData(guid, { isSuperuser: ref(isAdmin), selectDefault })
      return () => null
    },
  })
  return { guid, ...detail }
}

beforeEach(() => {
  socket.onReconnected.mockReturnValue(socket.detach)
  getMediaItem.mockImplementation(async (guid) => ({ guid, media_type: 'MOVIES' }))
  getMediaItemChildren.mockResolvedValue([])
  getMediaAvailability.mockResolvedValue({ status: 'available' })
  getMediaUserData.mockResolvedValue({})
  getMediaDownloads.mockResolvedValue([])
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
  vi.resetAllMocks()
})

it('buffers new item events until the matching detail is loaded and releases the old target', async () => {
  getMediaAvailability.mockResolvedValueOnce({ target_guid: 'first-episode' })
  const detail = setup('old', true)
  await flushPromises()
  const old = socket.subscribe.mock.calls[0][2]
  expect(socket.subscribe).toHaveBeenCalledWith('media_item', 'first-episode', old)
  const pending = Promise.withResolvers()
  getMediaItem.mockReturnValueOnce(pending.promise)
  detail.guid.value = 'next'
  await nextTick()
  expect(socket.unsubscribe).toHaveBeenCalledWith('media_item', 'first-episode', old)
  expect(socket.unsubscribe).toHaveBeenCalledWith('media_item', 'old', old)
  const [, id, receive] = socket.subscribe.mock.calls.at(-1)
  expect(id).toBe('next')
  old('releases_updated')
  receive('files_updated')
  receive('files_updated')
  receive('media_available')
  await flushPromises()
  expect(detail.mediaItem.value).toBeNull()
  expect(getMediaItem).toHaveBeenCalledTimes(2)
  expect(getMediaAvailability).toHaveBeenCalledTimes(1)
  pending.resolve({ guid: id, media_type: 'MOVIES', files: [{ guid: 'before' }] })
  getMediaItem.mockResolvedValueOnce({ guid: id, files: [{ guid: 'after' }] })
  await flushPromises()
  expect(getMediaItem).toHaveBeenCalledTimes(3)
  expect(getMediaItem).toHaveBeenLastCalledWith(id, expect.objectContaining({ load_files: true }))
  expect(detail.files.value).toEqual([{ guid: 'after' }])
  expect(getMediaAvailability.mock.calls.map(([id]) => id)).toEqual(['old', 'next', 'next'])
  expect(getMediaDownloads.mock.calls.map(([id]) => id)).toEqual(['old', 'next'])
})

it('ignores a failed parent lookup after switching to another title', async () => {
  const parent = Promise.withResolvers()
  getMediaItem.mockResolvedValueOnce({
    guid: 'episode',
    media_type: 'EPISODES',
    parent_guid: 'season',
  })
  getMediaSummary.mockReturnValueOnce(parent.promise)
  const detail = setup('episode')
  await flushPromises()
  detail.guid.value = 'film'
  await flushPromises()
  parent.reject(new Error('late parent error'))
  await flushPromises()
  expect(getMediaAvailability).toHaveBeenCalledExactlyOnceWith('film')
  expect(getMediaUserData).toHaveBeenCalledExactlyOnceWith('film', { includeDescription: false })
  expect(detail.loading.value).toBe(false)
  expect(detail.parentItem.value).toBeNull()
  expect(detail.mediaItem.value.guid).toBe('film')
})

it('rejects late preview, content and socket calls even when the same title is reloaded', async () => {
  const pending = Promise.withResolvers()
  getMediaItem.mockReturnValueOnce(pending.promise)
  const detail = setup('film')
  const preview = getMediaItem.mock.calls[0][1].onPreview
  const old = socket.subscribe.mock.calls[0][2]
  await detail.loadMediaItem()
  old('files_updated')
  preview({ guid: 'film', title: 'stale' })
  pending.resolve({ guid: 'film', title: 'stale' })
  await flushPromises()
  expect(detail.mediaItem.value.title).toBeUndefined()
  expect(detail.preview.value).toBeNull()
  expect(getMediaItem).toHaveBeenCalledTimes(2)
  expect(getMediaAvailability).toHaveBeenCalledTimes(1)
})

it('coalesces album events, rejects late cache refreshes and stops reconnect work on unmount', async () => {
  vi.useFakeTimers()
  getMediaItem.mockResolvedValue({ guid: 'album', media_type: 'ALBUMS' })
  getMediaItemChildren
    .mockResolvedValueOnce([{ guid: 'cached' }])
    .mockResolvedValue([{ guid: 'live' }])
  const detail = setup('album')
  await flushPromises()
  const receive = socket.subscribe.mock.calls[0][2]
  const refresh = getMediaItemChildren.mock.calls[0][2]
  const reconnect = socket.onReconnected.mock.calls[0][0]
  expect(detail.children.value[0].guid).toBe('cached')
  receive('children_updated')
  receive('children_updated')
  reconnect()
  await vi.advanceTimersByTimeAsync(200)
  refresh([{ guid: 'stale' }])
  expect(invalidateChildren).toHaveBeenCalledExactlyOnceWith('album')
  expect(getMediaItemChildren).toHaveBeenCalledTimes(2)
  expect(detail.children.value[0].guid).toBe('live')
  expect(getMediaDownloads).not.toHaveBeenCalled()
  expect(getMediaAvailability).toHaveBeenCalledTimes(2)
  receive('children_updated')
  wrapper.unmount()
  wrapper = null
  expect(socket.detach).toHaveBeenCalledTimes(1)
  expect(socket.unsubscribe).toHaveBeenCalledWith('media_item', 'album', receive)
  reconnect()
  await vi.advanceTimersByTimeAsync(200)
  expect(getMediaItemChildren).toHaveBeenCalledTimes(2)
  expect(getMediaAvailability).toHaveBeenCalledTimes(2)
})

it('detaches when navigation clears the id during an outstanding request', async () => {
  const pending = Promise.withResolvers()
  getMediaItem.mockReturnValueOnce(pending.promise)
  const detail = setup('film')
  detail.guid.value = ''
  await nextTick()
  pending.resolve({ guid: 'film' })
  await flushPromises()
  expect(socket.unsubscribe).toHaveBeenCalledTimes(1)
  expect(detail.errorKey.value).toBe('common.noIdProvided')
  expect(detail.loading.value).toBe(false)
  expect(getMediaUserData).not.toHaveBeenCalled()
})

const editions = [
  { guid: 'remixed', title: 'North Star IV Remixed', installed: true },
  { guid: 'standard', title: 'North Star IV', installed: false },
]

it('prefers the installed edition before triggering the download availability check', async () => {
  getMediaItem.mockResolvedValueOnce({
    guid: 'standard',
    media_type: 'GAMES',
    game_editions: editions,
  })
  const selectDefault = vi.fn().mockResolvedValue(undefined)
  setup('standard', false, selectDefault)
  await flushPromises()
  expect(selectDefault).toHaveBeenCalledWith('remixed')
  expect(getMediaAvailability).not.toHaveBeenCalled()
})

it('allows an explicit switch back to another edition and retains the actual launch ID', async () => {
  getMediaItem.mockImplementation(async (guid) => ({
    guid,
    media_type: 'GAMES',
    game_editions: editions,
  }))
  const selectDefault = vi.fn(() => false)
  const detail = setup('remixed', false, selectDefault)
  await flushPromises()
  expect(selectDefault).not.toHaveBeenCalled()
  expect(detail.mediaItem.value.guid).toBe('remixed')
  detail.guid.value = 'standard'
  await flushPromises()
  expect(detail.mediaItem.value.guid).toBe('standard')
  expect(getMediaAvailability).toHaveBeenLastCalledWith('standard')
})

it('receives the finished translation on the item channel even after a delayed provider read', async () => {
  const item = {
    guid: 'game',
    media_type: 'GAMES',
    description: 'Old',
    files: [{ guid: 'original' }],
  }
  getMediaItem.mockResolvedValueOnce(item)
  const detail = setup('game')
  await flushPromises()
  const [channel, id, receive] = socket.subscribe.mock.calls[0]
  expect([channel, id]).toEqual(['media_item', 'game'])
  const pending = Promise.withResolvers()
  reloadMediaItem
    .mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce({ ...item, description: 'Übersetzt', files: [] })
  receive('metadata_updated', { success: true })
  receive('metadata_updated', {})
  await flushPromises()
  expect(detail.mediaItem.value.description).toBe('Übersetzt')
  pending.resolve({ ...item, description: 'English' })
  await flushPromises()
  expect(detail.mediaItem.value.description).toBe('Übersetzt')
  expect(detail.mediaItem.value.files).toEqual(item.files)
  expect(reloadMediaItem).toHaveBeenCalledTimes(2)
})
