import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'

const api = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/features/playback/usePlay', async (original) => ({
  ...(await original()),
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

it.each([
  [null, 27, null],
  [42, 42, null],
  [0, 0, null],
  [12, 12, 'two'],
])(
  'resumes an audiobook chapter with a live offset of %s and keeps the sleep timer',
  async (live, position, chapter) => {
    const player = useAudioPlayerStore()
    player._audio = { play: vi.fn(), pause: vi.fn(), duration: 120, currentTime: 0 }
    player.shuffle = true
    player.repeat = 'all'
    await player.playBook(
      'story',
      {
        book_tracks: [
          { id: 'one', title: '1' },
          { id: 'two', title: '2' },
        ],
        book_title: 'Story',
        media_source_id: 'two',
        audio_only: true,
        audio_codec: 'opus',
        token: 'test',
      },
      { reading_cfi: chapter ? 'audio:one:89' : 'audio:two:27' },
      live,
      chapter,
    )
    expect(player.currentTrack.guid).toBe('two')
    expect(player._audio.currentTime).toBe(position)
    expect(player.hasNext).toBe(false)
    player.setBookSpeed(1.5)
    expect(player._audio.playbackRate).toBe(1.5)
    player.currentTime = 30
    await player._reportProgress(false)
    expect(api.post).toHaveBeenCalledWith(
      '/api/viewing-history',
      expect.objectContaining({
        content_type: 'book',
        content_guid: 'story',
        progress_percentage: 62.5,
        progress_seconds: 30,
        event_name: 'progress',
        telemetry: expect.objectContaining({ method: 'audio', audio_codec: 'opus' }),
        extra_data: '{"cfi":"audio:two:30"}',
      }),
    )
    player.setSleepTimer(15)
    await vi.advanceTimersByTimeAsync(15 * 60000)
    expect(player._audio.pause).toHaveBeenCalledOnce()
    expect(player.sleepMinutes).toBe(0)
  },
)
