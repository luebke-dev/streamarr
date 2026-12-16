import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAudioPlayerStore } from 'src/stores/audioPlayer'

const api = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('src/boot/axios', () => ({ api }))
vi.mock('src/composables/usePlay', () => ({
  getAudioFileUrl: () => 'file',
  getPlaylistUrl: vi.fn(),
}))
beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
  vi.resetAllMocks()
})
afterEach(() => vi.useRealTimers())

it('stops preparing a rejected track', async () => {
  const player = useAudioPlayerStore()
  api.post.mockResolvedValue({ data: { status: 'downloading' } })
  api.get.mockResolvedValue({ data: { status: 'unavailable', download_status: 'failed' } })
  const pending = player._loadAndPlay({ guid: 'track', title: 'Example' })
  await vi.advanceTimersByTimeAsync(5000)
  await pending
  expect(player.isLoading).toBe(false)
  expect(player.error).toBe('unavailable')
  expect(api.get).toHaveBeenCalledTimes(1)
})
it('does not poll after an immediate terminal response', async () => {
  const player = useAudioPlayerStore()
  api.post.mockResolvedValue({ data: { status: 'error' } })
  await player._loadAndPlay({ guid: 'track' })
  expect(api.get).not.toHaveBeenCalled()
  expect(player.isLoading).toBe(false)
})
it('ignores a failure arriving after a track change', async () => {
  const player = useAudioPlayerStore()
  api.post.mockResolvedValue({ data: { status: 'downloading' } })
  let finish
  api.get.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  const pending = player._loadAndPlay({ guid: 'old' })
  await vi.advanceTimersByTimeAsync(5000)
  player.close()
  finish({ data: { status: 'unavailable' } })
  await pending
  expect(player.error).toBeNull()
})
