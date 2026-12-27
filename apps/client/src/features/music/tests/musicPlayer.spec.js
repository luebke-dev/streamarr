import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { markRaw, reactive, ref } from 'vue'
import { playbackRetryDelays } from 'src/features/playback/usePlaybackRetry'
import { syncMusic } from 'src/features/music/musicConnect'
import { setActivePinia, createPinia } from 'pinia'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { timedLyrics, currentLine } from 'src/features/music/timedLyrics'
import {
  groupAlbumTracks,
  listeningQueue,
  remoteMusicQueue,
  playerTrack,
} from 'src/features/music/musicTracks'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
const library = vi.hoisted(() => ({ getMediaItemChildren: vi.fn(), invalidateChildren: vi.fn() }))
vi.mock('src/features/library/mediaApi', () => library)
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/features/playback/usePlay', async (original) => ({
  ...(await original()),
  getAudioFileUrl: (token) => 'local/' + token,
  getPlaylistUrl: vi.fn(),
}))

const tracks = ['one', 'two', 'three', 'four'].map((guid) => ({ guid, title: guid, duration: 200 }))
const ready = { data: { status: 'ready', audio_only: true, token: 'prepared' } }

it('adds only local album songs after an on-demand import and respects edits to the queue', async () => {
  const player = setup()
  const track = { ...tracks[1], refreshAlbum: 'album' }
  const songs = tracks.map((item, index) => ({
    ...item,
    media_type: 'SONGS',
    parent_guid: 'album',
    sequence_number: index + 1,
    availability_status: index === 3 ? 'missing' : 'available',
  }))
  library.getMediaItemChildren.mockResolvedValue([
    ...songs.reverse(),
    { ...songs[0], parent_guid: 'other' },
  ])
  player.currentTrack = track
  player.queue = [track]
  player.queueIndex = 0
  await player._refreshImportedAlbum(track, player._loadId)
  expect(library.invalidateChildren).toHaveBeenCalledWith('album')
  expect(player.queue.map((item) => item.guid)).toEqual(['one', 'two', 'three'])
  expect(player.queueIndex).toBe(1)
  player.queueIndex = 0
  player.queue = [track, tracks[3]]
  await player._refreshImportedAlbum(track, player._loadId)
  expect(player.queue.map((item) => item.guid)).toEqual(['two', 'four'])
})

function setup() {
  const player = useAudioPlayerStore()
  player.shuffle = false
  player.repeat = 'off'
  player._audio = {
    play: vi.fn(),
    pause: vi.fn(),
    load: vi.fn(),
    removeAttribute: vi.fn(),
    currentTime: 0,
  }
  return player
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
  api.post.mockResolvedValue(ready)
  api.get.mockResolvedValue({ data: { lyrics: 'Example' } })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  vi.resetAllMocks()
})

it('goes directly to the previous song on swipe without rewinding at the queue boundary', async () => {
  const player = setup()
  await player.playAlbum(tracks)
  await player.next()
  player.currentTime = 27
  await player.previous({ skip: true })
  expect(player.currentTrack.guid).toBe('one')
  player.currentTime = 43
  await player.previous({ skip: true })
  expect(player.currentTime).toBe(43)
  await player.previous()
  expect(player.currentTime).toBe(0)
})

it('plays an entire album, queues next without interrupting, and goes back in shuffled order', async () => {
  const player = setup()
  player.shuffle = true
  await player.playAlbum(tracks)
  const original = player.playOrder.map((i) => player.queue[i].guid)
  expect(new Set(original).size).toBe(4)
  expect(original[0]).toBe('one')
  player.addToQueue([{ guid: 'five' }, { guid: 'six' }], true)
  player.addToQueue(tracks[0])
  expect(player.currentTrack.guid).toBe('one')
  const order = [original[0], 'five', 'six', ...original.slice(1), 'one']
  expect(player.playOrder.map((i) => player.queue[i].guid)).toEqual(order)
  await player.next()
  expect(player.currentTrack.guid).toBe('five')
  await player.previous()
  expect(player.currentTrack.guid).toBe('one')
  for (const guid of order.slice(1)) {
    await player.next()
    expect(player.currentTrack.guid).toBe(guid)
  }
  expect(player.hasNext).toBe(false)
  expect(player._audio.play).toHaveBeenCalledTimes(9)
  player.removeFromQueue(0)
  expect(player.queue[player.queueIndex].guid).toBe('one')
  expect(player.playOrder.map((i) => player.queue[i].guid)).toEqual(order.slice(1))
})

it.each([{ status: 'downloading', download_phase: 'preparing' }, { status: 'downloadable' }])(
  'follows search with one acquisition request for $status then waits',
  async (match) => {
    const player = setup()
    api.post
      .mockResolvedValueOnce({ data: { status: 'searching' } })
      .mockResolvedValueOnce({ data: { status: 'downloading', download_phase: 'queued' } })
    api.get
      .mockResolvedValueOnce({ data: match })
      .mockResolvedValueOnce({
        data: { status: 'downloading', download_phase: 'transferring', download_progress: 38 },
      })
      .mockResolvedValueOnce({ data: { status: 'available' } })
    const playing = player.play(tracks[2])
    await vi.advanceTimersByTimeAsync(5000)
    expect(player.statusMessage).toBe('queued')
    await vi.advanceTimersByTimeAsync(5000)
    expect(player.statusMessage).toBe('transferring')
    expect(player.downloadProgress).toBe(38)
    expect(player._audio.play).not.toHaveBeenCalled()
    expect(api.post).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(5000)
    await playing
    expect(api.post).toHaveBeenCalledTimes(3)
    expect(player._audio.src).toBe('local/prepared')
    expect(player.currentTrack.guid).toBe('three')
  },
)

it('ends waiting on a queue pause without resuming or submitting another download', async () => {
  const player = setup()
  api.post.mockResolvedValueOnce({ data: { status: 'downloading', download_phase: 'queued' } })
  api.get.mockResolvedValueOnce({
    data: { status: 'downloading', download_status: 'Queued', download_phase: 'paused' },
  })
  const playing = player.play(tracks[1])
  await vi.advanceTimersByTimeAsync(5000)
  await playing
  expect(player.isLoading).toBe(false)
  expect(player.error).toBe('paused')
  expect(player.statusMessage).toBeNull()
  expect(player.requestedTrack.guid).toBe('two')
  await vi.advanceTimersByTimeAsync(60000)
  expect(api.post).toHaveBeenCalledTimes(1)
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(player._audio.play).not.toHaveBeenCalled()
  await player.retry()
  expect(player.error).toBeNull()
  expect(player.currentTrack.guid).toBe('two')
  expect(player._audio.src).toBe('local/prepared')
})

it.each([
  ['Paused', 'paused'],
  ['Failed', 'unavailable'],
  ['Cancelled', 'unavailable'],
])('does not poll an already stopped %s download from an older server', async (status, error) => {
  const player = setup()
  api.post.mockResolvedValueOnce({ data: { status: 'downloading', download_status: status } })
  await player.play(tracks[0])
  expect(player.error).toBe(error)
  expect(player.isLoading).toBe(false)
  expect(api.get).not.toHaveBeenCalled()
})

it('does not continue the old song or expose its lyrics under a failed selection', async () => {
  const player = setup()
  await player.playAlbum(tracks)
  api.post.mockResolvedValueOnce({ data: { status: 'request' } })
  await player.next()
  expect(player._audio.pause).toHaveBeenCalled()
  expect(player.currentTrack).toBeNull()
  expect(player.requestedTrack.guid).toBe('two')
  expect(player.error).toBe('request')
  expect(player.lyrics).toBeNull()
  await player.retry()
  expect(player.currentTrack.guid).toBe('two')
  player.close()
  expect(player._audio.removeAttribute).toHaveBeenCalledWith('src')
  expect(player.queue).toEqual([])
})

it('requests lyrics only for an open panel, caching a missing text until manual refresh', async () => {
  const player = setup()
  await player.playAlbum(tracks)
  await player.next()
  expect(api.get).not.toHaveBeenCalled()
  api.get.mockRejectedValueOnce({ response: { status: 404 } })
  await player.loadLyrics()
  await player.loadLyrics()
  expect(player.lyricsStatus).toBe('absent')
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(api.get).toHaveBeenCalledWith('/api/media/two/lyrics')
  await player.loadLyrics({ refresh: true })
  await player.loadLyrics()
  expect(api.get).toHaveBeenCalledTimes(2)
  expect(player.lyrics.lyrics).toBe('Example')
  await player.next()
  api.get.mockRejectedValueOnce({ response: { status: 503 } })
  await player.loadLyrics()
  expect(player.lyricsStatus).toBe('error')
  await player.loadLyrics()
  expect(player.lyricsStatus).toBe('ready')
})

it('does not use a previous lyric response after skipping twice', async () => {
  const player = setup()
  let done
  api.get.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        done = resolve
      }),
  )
  await player.playAlbum(tracks)
  const pending = player.loadLyrics()
  await player.next()
  await player.next()
  await player.loadLyrics()
  done({ data: { lyrics: 'stale' } })
  await pending
  expect(player.lyrics.lyrics).toBe('Example')
})

it('orders disc and track numbers including cached JSON, preserving featured artists', () => {
  const first = {
    guid: '1',
    title: 'Intro',
    sequence_number: 1,
    extra_data: { artist: 'Guest', duration_ms: 161500, disc_number: 1 },
    files: [{}],
  }
  const second = { guid: '2', sequence_number: 2, extra_data: '{"disc_number":1}' }
  const third = {
    guid: '3',
    sequence_number: 1,
    extra_data: { disc_number: 2 },
    availability_status: 'available',
  }
  const ordered = groupAlbumTracks([third, second, first]).flatMap((disc) => disc.tracks)
  expect(ordered).toEqual([first, second, third])
  expect(listeningQueue(ordered)).toEqual([first, third])
  expect(listeningQueue(ordered, second)).toEqual([second])
  expect(listeningQueue([second, { guid: '4' }])).toEqual([second])
  expect(
    playerTrack(first, {
      artist: { title: 'Various Artists', guid: 'main' },
      album: { title: 'Together', guid: 'album' },
      getPosterUrl: (item) => (item.guid === 'album' ? 'art' : null),
    }),
  ).toMatchObject({
    duration: 161.5,
    artist: 'Guest',
    artistGuid: null,
    albumGuid: 'album',
    albumArt: 'art',
  })
})

it('keeps the active song inside the server handoff limit for large collections', () => {
  const many = Array.from({ length: 1002 }, (_, i) => ({ guid: String(i) }))
  for (const index of [0, 499, 500, 1001]) {
    const queue = remoteMusicQueue(many, index)
    expect(queue.ids).toHaveLength(500)
    expect(queue.ids[queue.index]).toBe(String(index))
  }
  expect(remoteMusicQueue(many, 1002)).toBeNull()
})

it('locates the active lyric on both forward and backwards seeks including LRC offsets', () => {
  const lines = timedLyrics(
    '[ar:Example]\n[offset:+200]\n[00:02.30][00:07.300] One\n[00:05.2] Two\n[00:05.2] Translation\n[00:99] Bad',
  )
  expect(lines).toEqual([
    { time: 2.1, text: 'One' },
    { time: 5, text: 'Two\nTranslation' },
    { time: 7.1, text: 'One' },
  ])
  expect([0, 5, 7.5, 3].map((time) => currentLine(lines, time))).toEqual([-1, 1, 2, 0])
  expect(timedLyrics('plain lyrics')).toEqual([])
})

it('saves before switching songs or closing, without double reporting an already paused position', async () => {
  const player = setup()
  const progress = () =>
    api.post.mock.calls.filter(([url]) => url === '/api/viewing-history').map(([, body]) => body)
  await player.playAlbum(tracks)
  player._audio.duration = 210
  player._maybeReportProgress()
  expect(progress()).toEqual([])
  player.seek(33.8)
  player._maybeReportProgress()
  player.seek(44.1)
  expect(progress().map((entry) => entry.progress_seconds)).toEqual([33, 44])
  await player.next()
  player.seek(22)
  player._flushProgress()
  player.close()
  expect(progress().map((row) => [row.song_guid, row.progress_seconds])).toEqual([
    ['one', 33],
    ['one', 44],
    ['two', 22],
  ])
})

it('does not undo a completed song when advancing or closing', async () => {
  const player = setup()
  await player.playAlbum(tracks)
  player._audio.duration = 210
  player._audio.ended = true
  player._onTrackEnded()
  await vi.runAllTimersAsync()
  player.close()
  expect(api.post.mock.calls.filter(([url]) => url === '/api/viewing-history')).toEqual([
    [
      '/api/viewing-history',
      {
        content_type: 'music',
        song_guid: 'one',
        progress_seconds: 210,
        event_name: 'finish',
        telemetry: expect.objectContaining({ method: 'audio' }),
        duration_seconds: 210,
        playback_id: expect.any(String),
        from_start: true,
      },
    ],
  ])
})

async function liveAudio() {
  const element = markRaw(new EventTarget())
  const emit = (event) => element.dispatchEvent(new Event(event))
  Object.assign(element, {
    duration: 200,
    currentTime: 0,
    paused: true,
    error: null,
    getAttribute: () => element.src,
    removeAttribute: () => {
      element.src = ''
    },
    pause: vi.fn(() => {
      element.paused = true
      emit('pause')
    }),
    load: vi.fn(() => {
      element.error = null
      element.currentTime = 0
      emit('timeupdate')
    }),
    play: vi.fn(async () => {
      element.paused = false
      emit('playing')
    }),
  })
  vi.stubGlobal(
    'Audio',
    class {
      constructor() {
        return element
      }
    },
  )
  const player = useAudioPlayerStore()
  await player.play(tracks[0], tracks)
  element.currentTime = 34.75
  emit('timeupdate')
  api.post.mockClear()
  const fail = (code = 2) => {
    element.error = { code }
    element.currentTime = 0
    element.paused = true
    emit('timeupdate')
    emit('pause')
    emit('error')
  }
  return { player, element, fail }
}

it('reconnects the same authorized stream at the last good time without starting a download', async () => {
  const { player, element, fail } = await liveAudio()
  fail()
  fail()
  expect(player.statusMessage).toBe('reconnecting')
  await vi.advanceTimersByTimeAsync(playbackRetryDelays[0])
  expect(element.load).toHaveBeenCalledOnce()
  expect(element.currentTime).toBe(34.75)
  expect(element.src).toBe('local/prepared')
  expect(player.isPlaying).toBe(true)
  expect(player.isLoading).toBe(false)
  expect(player.statusMessage).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
})

it('bounds retries even after repeated play failures', async () => {
  const { player, element, fail } = await liveAudio()
  element.play.mockRejectedValue(new Error('offline'))
  fail()
  await vi.runAllTimersAsync()
  expect(element.load).toHaveBeenCalledTimes(playbackRetryDelays.length)
  expect(player.error).toBe('unavailable')
  expect(player.isPlaying).toBe(false)
  expect(player.currentTime).toBe(34.75)
  expect(player.isLoading).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})

it('leaves decoding errors for manual action', async () => {
  const later = await liveAudio()
  later.fail(3)
  await vi.runAllTimersAsync()
  expect(later.element.load).not.toHaveBeenCalled()
  expect(later.player.error).toBeTruthy()
})

it.each(['pause', 'close', 'next'])('does not resume stale audio after %s', async (action) => {
  const { player, element, fail } = await liveAudio()
  fail()
  await player[action]()
  const count = element.play.mock.calls.length
  await vi.runAllTimersAsync()
  expect(element.play).toHaveBeenCalledTimes(count)
  expect(player.statusMessage).toBeNull()
  if (action === 'next') expect(player.currentTrack.guid).toBe('two')
  else expect(player.isPlaying).toBe(false)
})

it('discards the previous queue and pending retry on account change', async () => {
  const { player, element, fail } = await liveAudio()
  const auth = reactive({ user: { guid: 'first' } })
  const stop = syncMusic(player, { isConnected: ref(false) }, ref({ path: '/music' }), auth)
  fail()
  auth.user = null
  auth.user = { guid: 'second' }
  await vi.runAllTimersAsync()
  stop()
  expect(element.play).toHaveBeenCalledOnce()
  expect(player.currentTrack).toBeNull()
  expect(player.queue).toHaveLength(0)
  expect(api.post).not.toHaveBeenCalled()
})

it('continues read-only availability checks after a network interruption', async () => {
  const player = setup()
  api.post.mockResolvedValueOnce({ data: { status: 'downloading' } })
  api.get
    .mockRejectedValueOnce({ code: 'ERR_NETWORK' })
    .mockResolvedValueOnce({ data: { status: 'available' } })
  const pending = player.play(tracks[0], tracks)
  await vi.advanceTimersByTimeAsync(5000)
  expect(api.post).toHaveBeenCalledOnce()
  await vi.advanceTimersByTimeAsync(5000)
  await pending
  expect(player.currentTrack.guid).toBe('one')
  expect(api.post).toHaveBeenCalledTimes(2)
})

it('preserves a listen through seeking but starts a fresh one on repeat-one', async () => {
  const player = setup()
  await player.playAlbum(tracks)
  player.repeat = 'one'
  player._audio.duration = 210
  player.seek(34)
  player.seek(110)
  player._onTrackEnded()
  await vi.runAllTimersAsync()
  player.seek(34)
  const reports = api.post.mock.calls
    .filter(([url]) => url === '/api/viewing-history')
    .map(([, row]) => row)
  expect(reports.map((row) => row.progress_seconds)).toEqual([34, 110, 210, 34])
  expect(new Set(reports.slice(0, 3).map((row) => row.playback_id)).size).toBe(1)
  expect(reports[3].playback_id).not.toEqual(reports[0].playback_id)
  expect(reports.every((row) => row.from_start)).toBe(true)
  player.close()
})
