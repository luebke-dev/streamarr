import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAudioPlayerStore } from '../audioPlayer'
import { playbackVolume } from '../audioElements'
import { queueOptions, remoteMusicQueue } from '../musicTracks'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/features/playback/usePlay', () => ({
  requestPlayback: (id, params) =>
    api.post('/api/play/' + id, null, { params }).then((r) => r.data),
  getAudioFileUrl: (token) => 'media/' + token,
  getPlaylistUrl: vi.fn(),
}))

const elements = []
class TestAudio extends EventTarget {
  constructor() {
    super()
    elements.push(this)
  }
  duration = 60
  currentTime = 0
  readyState = 4
  paused = true
  ended = false
  src = ''
  event(type) {
    this.dispatchEvent(new Event(type))
  }
  load() {}
  pause() {
    this.paused = true
    this.event('pause')
  }
  play = vi.fn(async () => {
    this.paused = false
    this.event('playing')
  })
  removeAttribute() {
    this.src = ''
  }
  getAttribute() {
    return this.src
  }
  at(time) {
    this.currentTime = time
    this.event('timeupdate')
  }
  end() {
    this.ended = true
    this.currentTime = this.duration
    this.pause()
    this.event('ended')
  }
}

const playCalls = () => api.post.mock.calls.filter(([url]) => url.startsWith('/api/play/'))
const history = () =>
  api.post.mock.calls.filter(([url]) => url === '/api/viewing-history').map(([, row]) => row)
const songs = () => ['a', 'b', 'c'].map((guid) => ({ guid, title: guid }))
const ready = (name) => ({ data: { status: 'ready', audio_only: true, token: name } })
const settle = () => vi.advanceTimersByTimeAsync(0)
let player
beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('Audio', TestAudio)
  elements.length = 0
  setActivePinia(createPinia())
  player = useAudioPlayerStore()
  player.repeat = 'off'
  player.shuffle = false
  player.setVolume(0.8, false)
  api.post.mockReset().mockImplementation(async (path) => ready(path.split('/').pop()))
})
afterEach(() => {
  player.close({ report: false })
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('preloads just one local source and hands over at end without another play request', async () => {
  await player.playAlbum(songs())
  const [first] = elements
  first.at(21)
  expect(playCalls()).toHaveLength(1)
  first.at(50)
  first.at(55)
  await settle()
  expect(playCalls()).toHaveLength(2)
  expect(playCalls()[1][2].params.local_only).toBe(true)
  expect(elements[1].play).not.toHaveBeenCalled()
  expect(player.currentTrack.guid).toBe('a')
  first.end()
  expect(elements[1].play).toHaveBeenCalledOnce()
  expect(player.currentTrack.guid).toBe('b')
  expect(player.isPlaying).toBe(true)
  expect(first.src).toBe('')
  first.end()
  expect(history().filter((r) => r.progress_seconds === 60)).toHaveLength(1)
  expect(playCalls()).toHaveLength(2)
  expect(player.queueIndex).toBe(1)
})

it('crossfades by audio clock, with a working volume and no music left after pause', async () => {
  player.configureMusic({ music_crossfade_seconds: 4, music_replaygain: 'album' })
  const queue = songs()
  queue[1].replayGain = { album_db: -6 }
  await player.playAlbum(queue)
  const [first] = elements
  first.at(50)
  await settle()
  expect(elements[1].paused).toBe(true)
  first.at(56)
  await settle()
  const second = elements[1]
  expect(player.currentTrack.guid).toBe('b')
  expect(first.volume).toBeCloseTo(0.8)
  expect(second.volume).toBe(0)
  first.at(58)
  second.at(2)
  await vi.advanceTimersByTimeAsync(32)
  expect(first.volume).toBeCloseTo(0.4)
  expect(second.volume).toBeCloseTo(0.2, 2)
  player.setVolume(0.4, false)
  expect(first.volume).toBeCloseTo(0.2)
  player.pause()
  expect(first.paused && second.paused).toBe(true)
  expect(first.src).toBe('')
  expect(second.volume).toBeCloseTo(0.2, 2)
  expect(player.isPlaying).toBe(false)
  expect(history().filter((r) => r.progress_seconds === 60)).toHaveLength(1)
})

it('discards delayed responses on seek, queue edits and close', async () => {
  let finish
  await player.playAlbum(songs())
  api.post
    .mockImplementationOnce(async () => ({}))
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
  const [first] = elements
  first.at(50)
  player.seek(2)
  finish(ready('old'))
  await settle()
  expect(elements).toHaveLength(1)
  first.at(52)
  await settle()
  expect(elements[1].src).toBe('media/b')
  player.addToQueue({ guid: 'new' }, true)
  expect(elements[1].src).toBe('')
  first.at(53)
  await settle()
  expect(elements[2].src).toBe('media/new')
  player.close()
  expect(elements.every((el) => !el.src && el.paused)).toBe(true)
})

it('does not disturb playing, pause, or history on a failed preload', async () => {
  api.post.mockImplementation(async (url) =>
    url === '/api/play/b' ? { data: { status: 'unavailable' } } : ready('a'),
  )
  await player.playAlbum(songs())
  elements[0].at(48)
  await settle()
  expect(player.error).toBeNull()
  expect(player.isPlaying).toBe(true)
  expect(elements).toHaveLength(1)
  player.configureMusic({ music_gapless: false, music_crossfade_seconds: 6 })
  elements[0].at(59)
  await settle()
  expect(playCalls()).toHaveLength(2)
})

it('preserves duplicate queue slots, shuffle history and repeat on another device', async () => {
  const queue = songs()
  queue.push(queue[0])
  await player.play(queue[3], queue, 9, 3, {
    order: [2, 3, 1, 0],
    repeat: 'all',
    radio_seed: 'seed',
  })
  expect(player.playOrder).toEqual([2, 3, 1, 0])
  const serialized = remoteMusicQueue(player.queue, player.queueIndex, queueOptions(player))
  expect(serialized).toEqual({
    ids: ['a', 'b', 'c', 'a'],
    index: 3,
    order: [2, 3, 1, 0],
    repeat: 'all',
    radio_seed: 'seed',
  })
  elements[0].at(50)
  await settle()
  elements[0].end()
  expect(player.currentTrack.guid).toBe('b')
  await player.previous({ skip: true })
  expect(player.queueIndex).toBe(3)
  expect(player.playOrder).toEqual([2, 3, 1, 0])
})

it('limits positive ReplayGain to the song peak, falls back to track gain and ignores books', () => {
  player.configureMusic({ music_replaygain: 'album' })
  const track = { replayGain: { track_db: 12, track_peak: 0.9 } }
  expect(playbackVolume(player, track)).toBeCloseTo(0.8 / 0.9)
  track.replayGain.track_peak = NaN
  expect(playbackVolume(player, track)).toBe(0.8)
  track.replayGain.album_db = -6
  expect(playbackVolume(player, track)).toBeCloseTo(0.4, 2)
  expect(playbackVolume(player, { ...track, bookGuid: 'book' })).toBe(0.8)
})

it.each(['play', 'pause', 'disable'])(
  'respects %s when radio resolves after the last song ends',
  async (action) => {
    let answer
    api.post.mockImplementation(async (url) =>
      url === '/api/music/mixes'
        ? new Promise((resolve) => {
            answer = resolve
          })
        : ready('a'),
    )
    player.configureMusic({ music_autoplay: true })
    await player.play(songs()[0])
    elements[0].at(56)
    elements[0].end()
    if (action === 'pause') player.pause()
    if (action === 'disable') player.configureMusic({ music_autoplay: false })
    answer({ data: { tracks: [{ guid: 'b', title: 'B' }] } })
    await settle()
    if (action === 'play') {
      expect(player.currentTrack.guid).toBe('b')
      expect(player.isPlaying).toBe(true)
      expect(playCalls()[1][2].params.local_only).toBe(true)
      return
    }
    expect(player.isPlaying).toBe(false)
    expect(player.queue.map((track) => track.guid)).toEqual(['a'])
    expect(playCalls()).toHaveLength(1)
  },
)

it('only appends radio once with autoplay on, never using on-demand acquisition', async () => {
  api.post.mockImplementation(async (url) =>
    url === '/api/music/mixes'
      ? {
          data: { tracks: [{ guid: 'b', title: 'B' }], source: 'library', radio_seed: 'artist' },
        }
      : ready('a'),
  )
  await player.play(songs()[0])
  elements[0].at(47)
  expect(api.post.mock.calls.some(([url]) => url === '/api/music/mixes')).toBe(false)
  player.configureMusic({ music_autoplay: true })
  elements[0].at(48)
  elements[0].at(50)
  await settle()
  expect(api.post.mock.calls.filter(([url]) => url === '/api/music/mixes')).toHaveLength(1)
  expect(player.queue.map((t) => t.guid)).toEqual(['a', 'b'])
  expect(playCalls()[1][2].params.local_only).toBe(true)
  elements[0].end()
  expect(player.currentTrack.guid).toBe('b')
})
