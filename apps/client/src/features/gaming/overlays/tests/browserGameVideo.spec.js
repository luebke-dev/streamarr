import { mount } from '@vue/test-utils'
import { defineComponent, h, ref } from 'vue'
import { expect, it, vi } from 'vitest'
import { useBrowserGameVideo } from 'src/features/gaming/overlays/useBrowserGameVideo'

const mocks = vi.hoisted(() => ({ ready: vi.fn(), create: vi.fn() }))
vi.mock('video.js', () => ({ default: mocks.create }))
vi.mock('src/features/playback/usePlay', () => ({}))
vi.mock('src/features/playback/useStreamReadiness', () => ({
  useStreamReadiness: () => ({
    waitForHlsStreamReady: mocks.ready,
    cancelStreamReadiness: vi.fn(),
  }),
}))

it('resumes a paused HLS companion at the stream offset and cleans up the media player', async () => {
  const events = {},
    xhr = { onRequest: vi.fn(), offRequest: vi.fn() }
  const v = {
    on: (names, callback) => {
      for (const k of [names].flat()) events[k] = callback
    },
    one: (name, callback) => {
      events[name] = callback
    },
    volume: vi.fn(),
    src: vi.fn(),
    dispose: vi.fn(),
    play: vi.fn(),
    currentTime: vi.fn(() => 4),
    duration: () => 40,
    paused: () => true,
    tech: () => ({ vhs: { xhr } }),
    seekable: () => ({ length: 1, start: () => 0, end: () => 12 }),
  }
  mocks.create.mockReturnValue(v)
  mocks.ready.mockResolvedValue(true)
  let player
  const onSeek = vi.fn()
  const wrapper = mount(
    defineComponent({
      setup() {
        const host = ref(null)
        player = useBrowserGameVideo(host, { onProgress: vi.fn(), onSeek })
        return () => h('div', { ref: host })
      },
    }),
  )
  try {
    await player.open({
      token: 'test-token',
      url: '/api/stream/media/playlist.m3u8',
      mimeType: 'application/x-mpegURL',
      sessionId: 'media',
      isTranscode: true,
      streamOffset: 90,
      startPosition: 94,
      startPaused: true,
      videoVolume: 0.6,
    })
    events.loadedmetadata()
    expect(v.src).toHaveBeenCalledWith({
      src: '/api/stream/media/playlist.m3u8',
      type: 'application/x-mpegURL',
    })
    expect(mocks.ready).toHaveBeenCalledWith('media', 'test-token')
    const [authorize] = xhr.onRequest.mock.lastCall
    expect(authorize({ uri: '/api/stream/media/media_000.ts' }).headers.Authorization).toBe(
      'Bearer test-token',
    )
    expect(authorize({ uri: '/api/stream/other/file.ts' }).headers).toBeUndefined()
    expect(
      authorize({ uri: 'https://other.invalid/api/stream/media/test.ts' }).headers,
    ).toBeUndefined()
    expect(player.state.value).toMatchObject({
      position: 94,
      duration: 130,
      loaded: true,
      paused: true,
    })
    expect(v.play).not.toHaveBeenCalled()
    expect(v.volume).toHaveBeenCalledWith(0.6)
    player.seek(6, true)
    expect(v.currentTime).toHaveBeenCalledWith(10)
    player.seek(30)
    expect(onSeek).toHaveBeenCalledWith(30, true)
    player.stop()
    events.ended()
    expect(player.state.value).toEqual({})
    expect(v.dispose).toHaveBeenCalledOnce()
  } finally {
    wrapper.unmount()
  }
})
