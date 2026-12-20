import { mount } from '@vue/test-utils'
import { ref } from 'vue'
import { expect, it, vi } from 'vitest'
import { useVideoPlayerEvents } from 'src/composables/useVideoPlayerEvents'

vi.mock('src/composables/usePlay', () => ({ getTrickplayManifest: vi.fn() }))

it.each([
  [600, 425],
  [1000, 25],
])('saves one absolute pause position for a %i-second stream', (length, expected) => {
  const handlers = {}
  const player = {
    on: (event, fn) => {
      handlers[event] = fn
    },
    currentTime: () => 25,
    duration: () => length,
  }
  const updateProgress = vi.fn()
  const publish = vi.fn()
  const videoJsPlayer = ref(null)
  const wrapper = mount({
    render: () => null,
    setup() {
      const events = useVideoPlayerEvents({
        videoJsPlayer,
        playerState: ref(null),
        videoElement: ref(null),
        playToken: ref(''),
        sessionId: ref(''),
        playbackRefs: {
          videoDuration: ref(1000),
          duration: ref(length),
          transcodeStartPosition: ref(400),
          isPlaying: ref(true),
        },
        progress: { updateProgress },
        playbackStatus: { publish },
        partySync: { attachToPlayer: vi.fn(), pushPlayerState: vi.fn() },
      })
      events.onPlayerMounted({ player, state: { muted: true } })
    },
  })
  handlers.pause()
  expect(updateProgress).toHaveBeenCalledWith(expected, 1000, { isPaused: true })
  expect(publish).toHaveBeenCalledWith({
    isPlaying: false,
    position: expected,
    duration: 1000,
    volume: 0,
  })
  videoJsPlayer.value = null
  handlers.pause()
  expect(updateProgress).toHaveBeenCalledTimes(1)
  wrapper.unmount()
})
