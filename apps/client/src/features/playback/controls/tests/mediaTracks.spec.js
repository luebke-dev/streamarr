import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { ref, shallowRef } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { api } from 'src/shared/api/client'
import { useVideoPlayerStore } from '../../videoPlayer'
import { getMediaStreams } from '../../usePlay'
import { useMediaTracks } from '../useMediaTracks'

vi.mock('src/features/playback/usePlay', () => ({ getMediaStreams: vi.fn() }))
vi.mock('src/shared/api/client', () => ({
  api: { put: vi.fn(), get: vi.fn(async () => ({ data: {} })) },
}))

let wrapper
function controls() {
  const pinia = createPinia()
  const store = useVideoPlayerStore(pinia)
  store.trackPreferences = { selected_audio_track_index: 3, selected_subtitle_track_id: 'fr' }
  const id = ref('episode')
  const texts = [{ kind: 'subtitles', label: 'French', mode: 'disabled' }]
  const player = shallowRef({
    on: vi.fn(),
    off: vi.fn(),
    textTracks: () => texts,
    addRemoteTextTrack: vi.fn(),
  })
  let tracks
  wrapper = mount(
    {
      setup() {
        tracks = useMediaTracks({
          getContentId: () => id.value,
          getContentType: () => 'episode',
          getPlayer: () => player.value,
          getStreamInfo: () => null,
          onChangeAudioTrack: vi.fn(),
          onSelectQuality: vi.fn(),
        })
        return () => null
      },
    },
    { global: { plugins: [pinia] } },
  )
  function emit(name) {
    for (const [event, listener] of player.value.on.mock.calls) {
      if (event === name) listener()
    }
  }
  return { id, store, player, tracks, texts, emit }
}

const media = {
  audio_streams: [{ stream_index: 0 }, { stream_index: 3 }],
  subtitle_streams: [{ id: 'fr', title: 'French', language: 'fr' }],
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.clearAllMocks()
  vi.useRealTimers()
})

it('shares startup preferences and fetches each track list once even on a slow reply', async () => {
  vi.useFakeTimers()
  const pending = Promise.withResolvers()
  getMediaStreams.mockReturnValue(pending.promise)
  const { store, tracks, texts } = controls()
  texts.push({ kind: 'metadata', mode: 'hidden' })
  await vi.advanceTimersByTimeAsync(5000)
  expect(getMediaStreams).toHaveBeenCalledOnce()
  pending.resolve(media)
  await flushPromises()
  expect(api.get).not.toHaveBeenCalled()
  expect(store.currentAudioStreamIndex).toBe(3)
  expect(tracks.currentSubtitle.value).toBe(0)
  expect(texts[0].mode).toBe('showing')
  expect(texts[1].mode).toBe('hidden')
})

it('retries an empty track list once and cancels that retry when leaving', async () => {
  vi.useFakeTimers()
  getMediaStreams.mockResolvedValue({})
  const { id } = controls()
  await vi.advanceTimersByTimeAsync(4000)
  expect(getMediaStreams).toHaveBeenCalledTimes(2)
  id.value = 'next'
  await flushPromises()
  wrapper.unmount()
  wrapper = null
  await vi.runAllTimersAsync()
  expect(getMediaStreams).toHaveBeenCalledTimes(3)
})

it('ignores a previous file even if the selection changed back to the same ID', async () => {
  const pending = Promise.withResolvers()
  getMediaStreams.mockReturnValueOnce(pending.promise).mockResolvedValue(media)
  const { store } = controls()
  store.currentMediaSourceId = 'alternate'
  await flushPromises()
  store.currentMediaSourceId = null
  await flushPromises()
  pending.resolve({ audio_streams: [{ stream_index: 91 }] })
  await flushPromises()
  expect(store.audioTracks.map((track) => track.streamIndex)).toEqual([0, 3])
  expect(getMediaStreams).toHaveBeenCalledTimes(3)
})

it('discards late track lists after teardown', async () => {
  const pending = Promise.withResolvers()
  getMediaStreams.mockReturnValue(pending.promise)
  const { store } = controls()
  wrapper.unmount()
  wrapper = null
  pending.resolve(media)
  await flushPromises()
  expect(store.audioTracks).toEqual([])
})

it('does not attach a late subtitle when subtitles have since been disabled', async () => {
  getMediaStreams.mockResolvedValue({
    subtitle_streams: [{ id: 'fr', content_url: '/caption', source: 'external' }],
  })
  const pending = Promise.withResolvers()
  api.get.mockImplementation((path) =>
    path === '/caption'
      ? pending.promise
      : Promise.resolve({ data: { selected_subtitle_track_id: 'fr' } }),
  )
  const { tracks, player } = controls()
  await flushPromises()
  expect(api.get).toHaveBeenCalledWith('/caption', expect.anything())
  tracks.selectSubtitle(null)
  pending.resolve({ data: 'WEBVTT' })
  await flushPromises()
  expect(player.value.addRemoteTextTrack).not.toHaveBeenCalled()
  expect(tracks.currentSubtitle.value).toBeNull()
})

it('keeps an in-flight managed caption when Video.js starts the same file', async () => {
  getMediaStreams.mockResolvedValue({
    subtitle_streams: [{ id: 'fr', content_url: '/caption', source: 'external' }],
  })
  const pending = Promise.withResolvers()
  api.get.mockReturnValue(pending.promise)
  const { player, tracks, emit } = controls()
  const track = { mode: 'disabled' }
  player.value.addRemoteTextTrack.mockReturnValue({ track })
  await flushPromises()
  emit('loadstart')
  emit('loadedmetadata')
  pending.resolve({ data: 'WEBVTT' })
  await flushPromises()
  expect(api.get).toHaveBeenCalledOnce()
  expect(track.mode).toBe('showing')
  expect(tracks.currentSubtitle.value).toBe(0)
  expect(api.put).not.toHaveBeenCalled()
})

it.each([true, false])(
  'waits for embedded tracks and respects the latest choice (enabled %s)',
  async (enabled) => {
    getMediaStreams.mockResolvedValue(media)
    const { texts, tracks, emit } = controls()
    const text = texts.pop()
    await flushPromises()
    emit('loadstart')
    if (!enabled) await tracks.selectSubtitle(null)
    texts.push(text)
    emit('loadedmetadata')
    expect(text.mode).toBe(enabled ? 'showing' : 'disabled')
    expect(tracks.currentSubtitle.value).toBe(enabled ? 0 : null)
    expect(api.put).toHaveBeenCalledTimes(enabled ? 0 : 1)
  },
)

it('attaches managed captions after metadata and reuses the converted track across quality switches', async () => {
  getMediaStreams.mockResolvedValue({
    subtitle_streams: [{ id: 'fr', content_url: '/caption', source: 'external' }],
  })
  api.get.mockResolvedValue({ data: 'WEBVTT' })
  const { player, tracks, emit } = controls()
  const first = { mode: 'disabled' }
  const next = { mode: 'disabled' }
  const video = player.value
  let ready = false
  video.readyState = () => (ready ? 1 : 0)
  video.addRemoteTextTrack
    .mockReturnValueOnce({ track: first })
    .mockReturnValueOnce({ track: next })
  await flushPromises()
  expect(video.addRemoteTextTrack).not.toHaveBeenCalled()
  emit('loadstart')
  ready = true
  emit('loadedmetadata')
  await flushPromises()
  expect(first.mode).toBe('showing')
  ready = false
  emit('loadstart')
  await flushPromises()
  expect(video.addRemoteTextTrack).toHaveBeenCalledOnce()
  ready = true
  emit('loadedmetadata')
  await flushPromises()
  expect(api.get).toHaveBeenCalledOnce()
  expect(video.addRemoteTextTrack).toHaveBeenCalledTimes(2)
  expect(video.addRemoteTextTrack.mock.calls[0][0].src).toBe(
    video.addRemoteTextTrack.mock.calls[1][0].src,
  )
  expect(next.mode).toBe('showing')
  expect(tracks.currentSubtitle.value).toBe(0)
  expect(api.put).not.toHaveBeenCalled()
})
