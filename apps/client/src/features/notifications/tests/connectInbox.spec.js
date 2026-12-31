import { it, expect, vi } from 'vitest'
import { ref, reactive, nextTick } from 'vue'
import { gameNotice } from 'src/features/notifications/inbox'
import {
  syncMusic,
  controlMusic,
  musicQueueIds,
  playMusicQueue,
} from 'src/features/music/musicConnect'
vi.mock('src/features/library/mediaApi', () => ({
  getMediaSummary: vi.fn(async () => ({ title: 'Selected', media_type: 'SONGS' })),
}))
vi.mock('src/shared/api/client', () => ({ api: {} }))

it('requires a current owned session and the same game before offering a resume action', () => {
  const detail = {
    extra_data: JSON.stringify({
      kind: 'idle_game',
      session_id: 'one',
      media_id: 'abc',
      minutes: 30,
    }),
  }
  const game = { session_id: 'one', media_id: 'abc' }
  expect(gameNotice(detail, []).session).toBeUndefined()
  expect(gameNotice(detail, [{ ...game, media_id: 'other' }]).session).toBeUndefined()
  expect(gameNotice(detail, [game]).session).toBe(game)
  expect(gameNotice({ extra_data: 'broken' }, [])).toBeNull()
})

it('publishes the music queue once, updates time and leaves game playback alone', async () => {
  const route = ref({ path: '/' })
  const ws = { updatePlaybackStatus: vi.fn(), isConnected: ref(true), currentPlayback: ref({}) }
  const a = { guid: 'a', title: 'A' }
  const player = reactive({
    queue: [a],
    queueIndex: 0,
    currentTime: 0,
    currentTrack: a,
    volume: 0.6,
    duration: 40,
    pause: vi.fn(),
  })
  const stop = syncMusic(player, ws, route)
  player.isPlaying = true
  await nextTick()
  expect(ws.updatePlaybackStatus.mock.calls[0][0].queue).toEqual({ index: 0, ids: ['a'] })
  player.currentTime = 1
  await nextTick()
  expect(ws.updatePlaybackStatus.mock.calls[1][0].queue).toBeUndefined()
  route.value = { path: '/play/game' }
  player.currentTime = 2
  await nextTick()
  expect(ws.updatePlaybackStatus).toHaveBeenCalledTimes(2)
  expect(controlMusic(player, 'pause', {})).toBe(true)
  expect(player.pause).toHaveBeenCalledOnce()
  stop()
})
it('retains a paused song, then clears the remote controls at the end of the queue', async () => {
  const song = { guid: 'a', title: 'A' }
  const player = reactive({
    currentTrack: song,
    queue: [song],
    queueIndex: 0,
    isPlaying: true,
    isLoading: false,
    currentTime: 10,
    duration: 30,
    _audio: { ended: false },
    hasNext: false,
  })
  const ws = {
    updatePlaybackStatus: vi.fn(),
    clearPlaybackStatus: vi.fn(),
    isConnected: ref(true),
    currentPlayback: ref({ mediaGuid: 'a', mediaType: 'audio' }),
  }
  const stop = syncMusic(player, ws, ref({ path: '/' }))
  player.isPlaying = false
  await nextTick()
  expect(ws.updatePlaybackStatus.mock.lastCall[0]).toMatchObject({
    isPlaying: false,
    mediaGuid: 'a',
  })
  expect(ws.clearPlaybackStatus).not.toHaveBeenCalled()
  player.currentTime = 30
  player._audio.ended = true
  await nextTick()
  expect(ws.clearPlaybackStatus).toHaveBeenCalledOnce()
  expect(ws.updatePlaybackStatus).toHaveBeenCalledOnce()
  ws.currentPlayback.value = { mediaType: 'game' }
  ws.isConnected.value = false
  await nextTick()
  expect(ws.clearPlaybackStatus).toHaveBeenCalledOnce()
  stop()
})

it('restores music position and the exact duplicate queue entry', async () => {
  const id = '00000000-0000-4000-8000-000000000001'
  const player = { play: vi.fn(), currentTrack: { guid: id } }
  expect(await playMusicQueue(player, [id, id], 1, 32)).toBe(true)
  expect(player.play).toHaveBeenCalledWith(
    expect.objectContaining({ guid: id, title: 'Selected' }),
    expect.any(Array),
    32,
    1,
  )
  expect(await playMusicQueue(player, ['../invalid'], 0, 0)).toBe(false)
})

it('accepts both music payloads in the same order and leaves mixed queues alone', () => {
  const ids = ['one', 'two', 'one']
  const items = ids.map((media_guid) => ({ media_guid, media_type: 'music' }))
  expect(musicQueueIds('play_command', { media_type: 'audio', item_ids: ids })).toEqual(ids)
  expect(musicQueueIds('play_queue', { items })).toEqual(ids)
  expect(musicQueueIds('play_queue', { items: [...items, { media_type: 'episode' }] })).toBeNull()
  expect(musicQueueIds('play_queue', { items: [] })).toBeNull()
  expect(musicQueueIds('pause', { items })).toBeNull()
})

it('appends or inserts music without interrupting playback and applies options idempotently', async () => {
  const id = '00000000-0000-4000-8000-000000000001'
  const player = {
    _loadId: 1,
    currentTrack: { guid: id },
    play: vi.fn(),
    addToQueue: vi.fn(),
    shuffle: false,
    toggleShuffle: vi.fn(),
    setRepeat: vi.fn(),
    setSleepTimer: vi.fn(),
  }
  expect(await playMusicQueue(player, [id], 0, 0, null, 'play_next')).toBe(true)
  expect(player.addToQueue).toHaveBeenLastCalledWith([expect.objectContaining({ guid: id })], true)
  expect(await playMusicQueue(player, [id], 0, 0, null, 'play_last')).toBe(true)
  expect(player.addToQueue).toHaveBeenLastCalledWith([expect.objectContaining({ guid: id })], false)
  expect(player.play).not.toHaveBeenCalled()
  expect(
    controlMusic(player, 'playback_options', { shuffle: false, repeat: 'all', sleep_minutes: 20 }),
  ).toBe(true)
  expect(player.toggleShuffle).not.toHaveBeenCalled()
  expect(player.setRepeat).toHaveBeenCalledWith('all')
  expect(player.setSleepTimer).toHaveBeenCalledWith(20)
})

it('publishes the whole audiobook and accepts only controls for the same book', async () => {
  const track = { guid: 'file', title: 'Chapter', bookGuid: 'book' }
  const player = reactive({
    currentTrack: track,
    queue: [track],
    currentTime: 0,
    duration: 120,
    pause: vi.fn(),
  })
  const ws = {
    updatePlaybackStatus: vi.fn(),
    clearPlaybackStatus: vi.fn(),
    isConnected: ref(true),
    currentPlayback: ref({}),
  }
  const stop = syncMusic(player, ws, ref({ path: '/' }))
  player.isPlaying = true
  await nextTick()
  const reported = ws.updatePlaybackStatus.mock.lastCall[0]
  expect(reported).toMatchObject({ mediaGuid: 'book', mediaType: 'audiobook', isPlaying: true })
  expect(reported.queue).toBeUndefined()
  expect(controlMusic(player, 'pause', { expected_media_guid: 'file' })).toBe(false)
  expect(controlMusic(player, 'pause', { expected_media_guid: 'book' })).toBe(true)
  expect(player.pause).toHaveBeenCalledOnce()
  ws.currentPlayback.value = reported
  player.currentTrack = null
  await nextTick()
  expect(ws.clearPlaybackStatus).toHaveBeenCalledOnce()
  stop()
})
