import { afterEach, expect, it, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { notificationArtwork } from 'src/features/library/artwork/usePosterSource'
import { watchAndroidAudio } from 'src/features/music/androidAudio'
import { androidAudioControls } from 'src/platform/android/media'

vi.mock('src/features/library/artwork/usePosterSource', () => ({
  notificationArtwork: vi.fn(async () => 'JPEG'),
}))
vi.mock('src/features/library/mediaApi', () => ({ getMediaItem: vi.fn() }))
vi.mock('src/features/remote-control/mediaHandoff', () => ({ confirmPlayback: vi.fn() }))

let dispose
afterEach(() => {
  dispose?.()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

it('keeps browser controls on the web, on iOS and in Android shells missing the audio bridge', () => {
  const plugin = { audioMedia: vi.fn() }
  const runtime = {
    Plugins: { StreamarrPlayer: plugin },
    isNativePlatform: () => true,
    getPlatform: () => 'android',
  }
  vi.stubGlobal('Capacitor', runtime)
  expect(androidAudioControls()).toBeNull()
  plugin.addListener = vi.fn()
  expect(androidAudioControls()).toBe(plugin)
  runtime.getPlatform = () => 'ios'
  expect(androidAudioControls()).toBeNull()
  runtime.getPlatform = () => 'android'
  runtime.isNativePlatform = () => false
  expect(androidAudioControls()).toBeNull()
})

function setup() {
  const auth = reactive({ user: { guid: 'owner' } })
  const player = reactive({
    _loadId: 1,
    currentTrack: {
      guid: 'one',
      title: 'First',
      artist: 'Band',
      albumTitle: 'Album',
      albumArt: '/api/posters/cover',
      url: 'private',
    },
    isPlaying: false,
    isLoading: false,
    duration: 123,
    currentTime: 0,
    hasPrevious: false,
    hasNext: true,
    bookSpeed: 1.5,
    _audio: { ended: false },
    pause: vi.fn(),
    resume: vi.fn(),
    next: vi.fn(),
    previous: vi.fn(),
    seek: vi.fn(),
    close: vi.fn(),
  })
  const remove = vi.fn()
  const plugin = { addListener: vi.fn(async () => ({ remove })), audioMedia: vi.fn(async () => {}) }
  const local = watchAndroidAudio(auth, player, plugin)
  dispose = local.stop
  const [[name, send]] = plugin.addListener.mock.calls
  expect(name).toBe('audio:command')
  const command = (command, key = '1:one', position) => send({ key, command, position })
  return { auth, player, command, publish: plugin.audioMedia, remove, active: local.active }
}

it('publishes the local song without a socket, URL or queue and sends its cover once', async () => {
  const { player, publish } = setup()
  expect(publish).not.toHaveBeenCalled()
  player.isPlaying = true
  await flushPromises()
  expect(publish).toHaveBeenLastCalledWith({
    key: '1:one',
    title: 'First',
    artist: 'Band',
    album: 'Album',
    art: 'JPEG',
    playing: true,
    buffering: false,
    duration: 123,
    position: 0,
    previous: false,
    next: true,
    book: false,
    speed: 1,
  })
  publish.mockClear()
  player.currentTime = 0.9
  await nextTick()
  expect(publish).not.toHaveBeenCalled()
  player.currentTime = 1.25
  await nextTick()
  expect(publish).toHaveBeenCalledOnce()
  expect(publish.mock.lastCall[0]).not.toHaveProperty('art')
  expect(notificationArtwork).toHaveBeenCalledOnce()
  player.isPlaying = false
  await nextTick()
  expect(publish.mock.lastCall[0]).toMatchObject({ playing: false, position: 1.25 })
})

it('restores artwork after video handed the notification back to the same song', async () => {
  const { player, publish } = setup()
  player.isPlaying = true
  await flushPromises()
  player.isPlaying = false
  await nextTick()
  publish.mockClear().mockResolvedValueOnce({ created: true })
  player.isPlaying = true
  await flushPromises()
  expect(publish).toHaveBeenCalledTimes(2)
  expect(publish.mock.lastCall[0]).toMatchObject({ art: 'JPEG', playing: true })
  expect(notificationArtwork).toHaveBeenCalledOnce()
})

it('routes system commands to the existing queue and ignores unavailable or stale actions', async () => {
  const { player, command, auth, remove } = setup()
  player.isPlaying = true
  await nextTick()
  command('pause')
  command('resume')
  command('seek', '1:one', 42.25)
  command('next')
  command('previous')
  expect(player.pause).toHaveBeenCalledOnce()
  expect(player.resume).toHaveBeenCalledOnce()
  expect(player.seek).toHaveBeenCalledWith(42.25)
  expect(player.next).toHaveBeenCalledOnce()
  expect(player.previous).not.toHaveBeenCalled()
  player._loadId++
  player.hasPrevious = true
  command('stop')
  expect(player.close).not.toHaveBeenCalled()
  await nextTick()
  command('previous', '2:one')
  command('stop', '2:one')
  expect(player.previous).toHaveBeenCalledOnce()
  expect(player.close).toHaveBeenCalledOnce()
  auth.user = null
  command('next', '2:one')
  dispose()
  dispose = null
  await flushPromises()
  expect(player.next).toHaveBeenCalledOnce()
  expect(remove).toHaveBeenCalledOnce()
})

it('keeps one service across a queue advance and discards late artwork from the old song', async () => {
  const { player, publish, active } = setup()
  let finish
  notificationArtwork.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve
      }),
  )
  player.isPlaying = true
  await nextTick()
  player._audio.ended = true
  player.isPlaying = false
  await nextTick()
  expect(active.value).toBe(true)
  player._audio.ended = false
  const second = { guid: 'two', title: 'Second', bookGuid: 'book', albumArt: '/api/posters/book' }
  Object.assign(player, {
    _loadId: 2,
    isPlaying: false,
    currentTrack: null,
    requestedTrack: second,
    isLoading: true,
  })
  await nextTick()
  Object.assign(player, { currentTrack: second, requestedTrack: null })
  await nextTick()
  Object.assign(player, { isLoading: false, isPlaying: true })
  await flushPromises()
  finish('STALE')
  await flushPromises()
  expect(publish).not.toHaveBeenCalledWith({})
  expect(publish.mock.lastCall[0]).toMatchObject({
    key: '2:two',
    book: true,
    speed: 1.5,
    art: 'JPEG',
  })
  expect(JSON.stringify(publish.mock.calls)).not.toContain('STALE')
})

it.each(['logout', 'ended', 'error', 'stop'])(
  'removes the local notification on %s',
  async (reason) => {
    const { player, publish, auth } = setup()
    player.isPlaying = true
    await nextTick()
    if (reason === 'logout') auth.user = null
    if (reason === 'ended') {
      player.hasNext = false
      player._audio.ended = true
    }
    if (reason === 'error') player.error = 'unavailable'
    if (reason === 'stop') player.currentTrack = null
    player.isPlaying = false
    await flushPromises()
    expect(publish).toHaveBeenLastCalledWith({})
  },
)

it.each(['downloading', 'timeout'])(
  'keeps the session during an ordinary request and clears on %s',
  async (reason) => {
    vi.useFakeTimers()
    const { player, publish, active } = setup()
    player.isPlaying = true
    await nextTick()
    Object.assign(player, {
      currentTrack: null,
      requestedTrack: { guid: 'pending' },
      isLoading: true,
      isPlaying: false,
    })
    await nextTick()
    await vi.advanceTimersByTimeAsync(4000)
    expect(active.value).toBe(true)
    expect(publish).not.toHaveBeenCalledWith({})
    if (reason === 'downloading') {
      player.statusMessage = 'downloading'
      await nextTick()
    } else {
      await vi.advanceTimersByTimeAsync(6100)
    }
    expect(active.value).toBe(false)
    expect(publish).toHaveBeenLastCalledWith({})
  },
)
