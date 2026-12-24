import { mount } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { useViewingProgress } from 'src/features/playback/progress/useViewingProgress'

const post = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api: { post } }))
vi.mock('src/platform/authStorage', () => ({
  getAccessToken: () => 'test',
  getServerUrl: () => 'https://example.org',
}))

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

it.each([
  [600, 425],
  [1000, 25],
])('polling and unload agree for a %i-second stream', async (length, expected) => {
  vi.useFakeTimers()
  const send = vi.fn().mockResolvedValue({})
  vi.stubGlobal('fetch', send)
  const wrapper = mount({
    render: () => null,
    setup() {
      return useViewingProgress({
        uuid: ref('episode'),
        authStore: { user: {} },
        contentType: ref('episode'),
        videoJsPlayer: ref({ currentTime: () => 25, duration: () => length, paused: () => false }),
        videoDuration: ref(1000),
        duration: ref(length),
        transcodeStartPosition: ref(400),
        sessionId: ref(null),
        playToken: ref(null),
      })
    },
  })
  wrapper.vm.startProgressUpdates()
  await vi.advanceTimersByTimeAsync(30000)
  expect(post).toHaveBeenCalledWith(
    '/api/viewing-history/episode/progress',
    expect.objectContaining({ position_seconds: expected, duration_seconds: 1000 }),
  )
  wrapper.vm.saveProgressOnUnload()
  expect(JSON.parse(send.mock.calls[0][1].body)).toEqual(post.mock.calls[0][1])
  wrapper.unmount()
})
