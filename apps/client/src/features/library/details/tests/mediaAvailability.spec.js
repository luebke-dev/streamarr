import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useDownloadPolling } from 'src/features/downloads/useDownloadPolling'
import { useMediaAvailability } from 'src/features/library/details/useMediaAvailability'
import { getMediaAvailability, setMediaWatch } from 'src/features/library/mediaService'

const socket = vi.hoisted(() => ({ subscribe: vi.fn(), unsubscribe: vi.fn() }))
vi.mock('src/shared/api/useWebSocket', () => ({ useWebSocket: () => socket }))
vi.mock('src/features/library/mediaService', () => ({
  getMediaAvailability: vi.fn(),
  setMediaWatch: vi.fn(),
}))

let wrapper
function setup(factory) {
  let state
  wrapper = mount({
    setup() {
      state = factory()
      return () => null
    },
  })
  return state
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  wrapper?.unmount()
  vi.useRealTimers()
  vi.resetAllMocks()
})

function waitingPlayer(phase) {
  const onAvailable = vi.fn()
  const uuid = ref('episode')
  const onUnavailable = vi.fn()
  const polling = setup(() =>
    useDownloadPolling({
      uuid,
      status: ref('downloading'),
      loading: ref(false),
      onAvailable,
      onUnavailable,
    }),
  )
  if (phase) polling.setDownloadState({ download_phase: phase })
  polling.start()
  return { polling, onAvailable, onUnavailable, uuid }
}

it('resumes once when a socket event wins against a slow availability request', async () => {
  const { onAvailable } = waitingPlayer()
  const response = Promise.withResolvers()
  getMediaAvailability.mockReturnValue(response.promise)
  await vi.advanceTimersByTimeAsync(15000)
  expect(getMediaAvailability).toHaveBeenCalledTimes(1)
  const [, id, notify] = socket.subscribe.mock.calls[0]
  await notify('media_available', { media_item_id: id })
  response.resolve({ status: 'available' })
  await vi.advanceTimersByTimeAsync(5000)
  expect(onAvailable).toHaveBeenCalledTimes(1)
  expect(socket.unsubscribe).toHaveBeenCalledWith('media_item', id, notify)
})

it('ignores stale requests after restarting polling for the same episode', async () => {
  const { polling, onAvailable } = waitingPlayer()
  const response = Promise.withResolvers()
  getMediaAvailability
    .mockReturnValueOnce(response.promise)
    .mockResolvedValueOnce({ status: 'downloading', download_progress: 42 })
  await vi.advanceTimersByTimeAsync(5000)
  polling.start()
  response.resolve({ status: 'available' })
  await vi.advanceTimersByTimeAsync(5000)
  expect(onAvailable).not.toHaveBeenCalled()
  expect(polling.downloadProgress.value).toBe(42)
})

it('keeps the main subscription, follows the episode and ignores late replies on navigation', async () => {
  const mediaItem = ref({ guid: 'show' })
  const handler = vi.fn()
  const detail = setup(() =>
    useMediaAvailability({ mediaItem, ...socket, getWebSocketHandler: () => handler }),
  )
  getMediaAvailability
    .mockResolvedValueOnce({ target_guid: 'show' })
    .mockResolvedValueOnce({ target_guid: 'one' })
    .mockResolvedValueOnce({ target_guid: 'one' })
  await detail.refreshAvailability()
  await detail.refreshAvailability()
  await detail.refreshAvailability()
  expect(socket.unsubscribe).not.toHaveBeenCalled()
  expect(socket.subscribe).toHaveBeenCalledTimes(1)
  const response = Promise.withResolvers()
  getMediaAvailability.mockReturnValueOnce(response.promise)
  const pending = detail.refreshAvailability()
  detail.clearAvailabilityTimers()
  detail.unsubscribeAvailabilityTarget()
  response.resolve({ target_guid: 'two', status: 'downloading' })
  await pending
  expect(socket.unsubscribe).toHaveBeenCalledWith('media_item', 'one', handler)
  expect(socket.subscribe).toHaveBeenCalledTimes(1)
  expect(vi.getTimerCount()).toBe(0)
})

it('uses the server phase even when progress resets or reaches 100', () => {
  const { polling } = waitingPlayer()
  const set = (download_phase, download_progress) =>
    polling.setDownloadState({ download_phase, download_progress, download_status: 'downloading' })
  set('downloading', 75)
  set('downloading', 0)
  expect(polling.downloadPhase.value).toBe('downloading')
  set('retrying_release', 100)
  expect(polling.downloadPhase.value).toBe('retrying_release')
  set('downloading', 23)
  expect(polling.downloadPhase.value).toBe('downloading')
  set('importing', 45)
  expect(polling.downloadProgress.value).toBe(100)
  polling.setDownloadState({ download_status: 'Queued', download_progress: 0 })
  expect(polling.downloadPhase.value).toBe('queued')
})

it('watches the next episode once and ignores a late result on a different title', async () => {
  const mediaItem = ref({ guid: 'series' })
  const detail = setup(() => useMediaAvailability({ mediaItem, ...socket }))
  detail.availability.value = { status: 'unavailable', target_guid: 'episode', is_watched: false }
  const reply = Promise.withResolvers()
  setMediaWatch.mockReturnValueOnce(reply.promise)
  const pending = detail.toggleWatch()
  await detail.toggleWatch()
  expect(setMediaWatch).toHaveBeenCalledTimes(1)
  expect(setMediaWatch).toHaveBeenCalledWith('episode', true)
  mediaItem.value = { guid: 'next' }
  detail.availability.value = { status: 'unavailable', is_watched: false }
  reply.resolve({ is_watched: true })
  await pending
  expect(detail.availability.value.is_watched).toBe(false)
})

it('verifies the chosen platform before relaunching after a game import', async () => {
  const onAvailable = vi.fn()
  const polling = setup(() =>
    useDownloadPolling({
      uuid: ref('id'),
      status: ref('downloading'),
      loading: ref(false),
      onAvailable,
      gamePlatform: () => 'n64',
    }),
  )
  getMediaAvailability
    .mockResolvedValueOnce({ status: 'downloading', download_progress: 52 })
    .mockResolvedValueOnce({ status: 'available' })
  polling.start()
  const [, id, notify] = socket.subscribe.mock.calls[0]
  await notify('media_available', { media_item_id: id })
  expect(getMediaAvailability).toHaveBeenCalledWith('id', 'n64')
  expect(onAvailable).not.toHaveBeenCalled()
  expect(polling.downloadProgress.value).toBe(52)
  await notify('media_available', { media_item_id: id })
  expect(onAvailable).toHaveBeenCalledTimes(1)
})

it('resolves a finished search just once and never repeats a failed job automatically', async () => {
  const { polling, onAvailable, onUnavailable } = waitingPlayer('searching')
  getMediaAvailability.mockResolvedValue({ status: 'downloadable' })
  await vi.advanceTimersByTimeAsync(15000)
  expect(onAvailable).toHaveBeenCalledOnce()
  expect(onUnavailable).not.toHaveBeenCalled()
  polling.setDownloadState({ status: 'downloading' })
  polling.start()
  await vi.advanceTimersByTimeAsync(15000)
  expect(onUnavailable).toHaveBeenCalledExactlyOnceWith({ status: 'downloadable' })
  expect(onAvailable).toHaveBeenCalledOnce()
  expect(getMediaAvailability).toHaveBeenCalledTimes(2)
})

it('shows only metrics for the current phase and stops after a terminal state', async () => {
  const { polling, onAvailable, onUnavailable } = waitingPlayer('queued')
  getMediaAvailability
    .mockResolvedValueOnce({
      status: 'downloading',
      download_progress: 91,
      download_speed_bps: 12345,
    })
    .mockResolvedValueOnce({
      status: 'downloading',
      download_phase: 'extracting',
      download_progress: null,
    })
    .mockResolvedValueOnce({ status: 'unavailable' })
  await vi.advanceTimersByTimeAsync(5000)
  expect(polling.downloadSpeed.value).toBe(12345)
  expect(polling.downloadProgress.value).toBe(91)
  await vi.advanceTimersByTimeAsync(5000)
  expect(polling.downloadPhase.value).toBe('extracting')
  expect(polling.downloadProgress.value).toBeNull()
  expect(polling.downloadSpeed.value).toBeNull()
  await vi.advanceTimersByTimeAsync(20000)
  expect(onAvailable).not.toHaveBeenCalled()
  expect(onUnavailable).toHaveBeenCalledExactlyOnceWith({ status: 'unavailable' })
  expect(getMediaAvailability).toHaveBeenCalledTimes(3)
})

it.each([
  [403, 1],
  [503, 3],
])('bounds repeated status errors on HTTP %i', async (status, attempts) => {
  const { onAvailable, onUnavailable } = waitingPlayer('searching')
  getMediaAvailability.mockRejectedValue({ response: { status } })
  await vi.advanceTimersByTimeAsync(30000)
  expect(getMediaAvailability).toHaveBeenCalledTimes(attempts)
  expect(onAvailable).not.toHaveBeenCalled()
  expect(onUnavailable).toHaveBeenCalledExactlyOnceWith({ status: 'error' })
})

it('does not re-submit a search that unexpectedly returns to searching', async () => {
  const { polling, onAvailable, onUnavailable } = waitingPlayer('searching')
  getMediaAvailability.mockResolvedValue({ status: 'downloadable' })
  onAvailable.mockImplementationOnce(() => {
    polling.setDownloadState({ status: 'searching' })
    polling.start()
  })
  await vi.advanceTimersByTimeAsync(20000)
  expect(onAvailable).toHaveBeenCalledOnce()
  expect(onUnavailable).toHaveBeenCalledOnce()
  polling.reset()
  polling.setDownloadState({ status: 'searching' })
  polling.start()
  await vi.advanceTimersByTimeAsync(5000)
  expect(onAvailable).toHaveBeenCalledTimes(2)
})

it('stops waiting if playback after a lookup fails', async () => {
  const { onAvailable, onUnavailable } = waitingPlayer('searching')
  getMediaAvailability.mockResolvedValue({ status: 'downloadable' })
  onAvailable.mockRejectedValueOnce(new Error('play failed'))
  await vi.advanceTimersByTimeAsync(10000)
  expect(onUnavailable).toHaveBeenCalledExactlyOnceWith({ status: 'error' })
})
