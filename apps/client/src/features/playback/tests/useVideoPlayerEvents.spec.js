import { mount } from '@vue/test-utils'
import { ref } from 'vue'
import { expect, it, vi } from 'vitest'
import { useVideoPlayerEvents } from 'src/features/playback/useVideoPlayerEvents'

vi.mock('src/features/playback/usePlay', () => ({ getTrickplayManifest: vi.fn() }))

it('waits for playback before announcing a ready video and starts history once', () => {
  const handlers = {}
  const player = {
    on: (name, fn) => {
      handlers[name] = fn
    },
    currentTime: () => 0,
    duration: () => 700,
  }
  const publish = vi.fn()
  const reportPlaybackStarted = vi.fn()
  const wrapper = mount({
    render: () => null,
    setup() {
      const events = useVideoPlayerEvents({
        videoJsPlayer: ref(null),
        playerState: ref(null),
        videoElement: ref(null),
        playToken: ref(''),
        sessionId: ref(''),
        playbackRefs: {
          videoDuration: ref(700),
          duration: ref(700),
          transcodeStartPosition: ref(0),
          isPlaying: ref(false),
        },
        progress: { updateProgress: vi.fn(), lastPosition: ref(0), reportPlaybackStarted },
        playbackStatus: { publish },
        setupMediaSession: vi.fn(),
        partySync: {
          attachToPlayer: vi.fn(),
          pushPlayerState: vi.fn(),
          requestLateJoinerSync: vi.fn(),
        },
      })
      events.onPlayerMounted({ player, state: { volume: 1 } })
      events.onPlayerReady()
    },
  })
  handlers.pause()
  expect(publish).not.toHaveBeenCalled()
  expect(reportPlaybackStarted).not.toHaveBeenCalled()
  handlers.playing()
  handlers.playing()
  expect(reportPlaybackStarted).toHaveBeenCalledTimes(1)
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ isPlaying: true, position: 0 }),
  )
  handlers.pause()
  expect(publish).toHaveBeenLastCalledWith(
    expect.objectContaining({ isPlaying: false, position: 0 }),
  )
  wrapper.unmount()
})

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
