import { beforeEach, expect, it, vi } from 'vitest'
import {
  playLibraryMusic,
  playTracks,
  resolveMusicSelection,
} from 'src/features/music/musicPlayback'

const { play, cast, target, load, children, dialog, saved } = vi.hoisted(() => ({
  saved: vi.fn(),
  play: vi.fn(),
  cast: vi.fn(),
  target: {
    hasRemoteTarget: false,
    isNativeCastTarget: () => false,
    loadTargetSession: vi.fn(),
    clearTargetDevice: vi.fn(),
  },
  dialog: vi.fn(),
  load: vi.fn(),
  children: vi.fn(),
}))
vi.mock('src/shared/api/client', () => ({ api: { get: saved } }))
vi.mock('quasar', () => ({ Dialog: { create: dialog } }))
vi.mock('src/features/music/MusicTargetDialog.vue', () => ({ default: {} }))
vi.mock('src/features/music/audioPlayer', () => ({ useAudioPlayerStore: () => ({ play }) }))
vi.mock('src/features/remote-control/remoteControl', () => ({
  useRemoteControlStore: () => target,
}))
vi.mock('src/features/library/mediaApi', () => ({
  getMediaItem: load,
  getMediaItemChildren: children,
}))
vi.mock('src/features/remote-control/useMediaCastPlayback', () => ({ playRemoteMusicQueue: cast }))
vi.mock('src/shared/composables/useMediaFormatters', () => ({ getMediaImageUrl: () => null }))

const album = [1, 2, 3, 4].map((number) => ({
  title: 'Track ' + number,
  guid: String(number),
  sequence_number: number,
  parent_guid: 'album',
  media_type: 'SONGS',
  availability_status: number === 2 ? 'missing' : 'available',
}))

beforeEach(() => {
  vi.clearAllMocks()
  saved.mockResolvedValue({ data: null })
  load.mockResolvedValue(album[2])
  children.mockResolvedValue([...album].reverse())
  target.hasRemoteTarget = false
  target.targetDevice = null
  target.clearTargetDevice.mockImplementation(() => {
    target.hasRemoteTarget = false
    target.targetDevice = null
  })
  cast.mockResolvedValue(true)
})

it('resumes the last queue from another device at the correct repeated slot', async () => {
  const options = { repeat: 'all', order: [1, 2, 0], radio_seed: 'artist' }
  saved.mockResolvedValue({
    data: { tracks: [album[2], album[0], album[2]], index: 2, ...options },
  })
  await playLibraryMusic({ guid: '3' }, { resumeAt: 38 })
  expect(saved).toHaveBeenCalledWith('/api/music/queue/3', expect.any(Object))
  expect(children).not.toHaveBeenCalled()
  const [track, tracks, seconds, index, state] = play.mock.calls[0]
  expect(track).toBe(tracks[2])
  expect(tracks.map((entry) => entry.guid)).toEqual(['3', '1', '3'])
  expect(tracks.every((entry) => entry.localOnly)).toBe(true)
  expect({ seconds, index }).toEqual({ seconds: 38, index: 2 })
  expect(state).toEqual({ ...options, local_only: true })
})

it('ignores a mismatched snapshot and a slow resume that lost to a later selection', async () => {
  saved.mockResolvedValue({ data: { tracks: album, index: 0 } })
  await playLibraryMusic({ guid: '3' }, { resumeAt: 0 })
  expect(children).toHaveBeenCalledOnce()
  expect(play.mock.calls[0][0].guid).toBe('3')
  let resolve
  saved.mockImplementationOnce(
    () =>
      new Promise((ok) => {
        resolve = ok
      }),
  )
  const first = playLibraryMusic({ guid: '3' }, { resumeAt: 20 })
  await vi.waitFor(() => expect(resolve).toBeDefined())
  load.mockResolvedValue(album[0])
  await playLibraryMusic({ guid: '1' })
  resolve({ data: { tracks: album, index: 2 } })
  await first
  expect(play.mock.calls.map(([track]) => track.guid)).toEqual(['3', '1'])
})

function selectRemote(answer, mediaType = 'episode') {
  target.hasRemoteTarget = true
  target.targetDevice = { device_id: 'desktop', name: 'Desktop' }
  target.loadTargetSession.mockResolvedValue({
    now_playing: { media_type: mediaType, media_guid: 'watching', media_title: 'Video' },
  })
  dialog.mockImplementation(() => ({
    onOk(ok) {
      if (answer) ok(answer)
      return this
    },
    onDismiss(dismiss) {
      dismiss()
    },
  }))
}

it('offers local playback without interrupting the selected desktop video', async () => {
  selectRemote('local')
  await playTracks(album)
  expect(dialog).toHaveBeenCalledWith(
    expect.objectContaining({
      componentProps: { device: 'Desktop', title: 'Video', canReplace: true },
    }),
  )
  expect(target.clearTargetDevice).toHaveBeenCalledOnce()
  expect(cast).not.toHaveBeenCalled()
  expect(play).toHaveBeenCalledWith(album[0], album, 0, 0)
})

it('sends an explicit replacement for only the confirmed video', async () => {
  selectRemote('remote')
  const sent = vi.fn()
  await playTracks(album, 1, 21, sent)
  expect(cast).toHaveBeenCalledWith(target, album, 1, 21, 'watching')
  expect(sent).toHaveBeenCalledWith('Desktop')
  expect(play).not.toHaveBeenCalled()
})

it('cancels without sending anything on a dismissal, a game or a changed target', async () => {
  selectRemote(null)
  await playTracks(album)
  selectRemote('remote', 'game')
  await playTracks(album)
  selectRemote('local')
  const pending = playTracks(album)
  target.targetDevice = { device_id: 'different' }
  await pending
  expect(target.clearTargetDevice).not.toHaveBeenCalled()
  expect(cast).not.toHaveBeenCalled()
  expect(play).not.toHaveBeenCalled()
})

it('keeps ordinary audio casting a single click', async () => {
  selectRemote(null, 'audio')
  await playTracks(album)
  expect(dialog).not.toHaveBeenCalled()
  expect(cast).toHaveBeenCalledWith(target, album, 0, 0, undefined)
})

it('requests only one track for a missing album and remembers which album to refresh', async () => {
  const tracks = await resolveMusicSelection(
    { media_type: 'ALBUMS', guid: 'album' },
    { children: album.map((t) => ({ ...t, availability_status: 'missing' })) },
  )
  expect(tracks).toHaveLength(1)
  expect(tracks[0]).toMatchObject({ guid: '1', refreshAlbum: 'album' })
})

it('resumes at the saved second with only local siblings in disc order', async () => {
  expect(await playLibraryMusic({ guid: '3' }, { resumeAt: 32 })).toBe(true)
  expect(play).toHaveBeenCalledWith(
    expect.objectContaining({ guid: '3' }),
    expect.any(Array),
    32,
    1,
  )
  expect(play.mock.calls[0][1].map((t) => t.guid)).toEqual(['1', '3', '4'])
})

it('resumes the same queue on the selected remote device', async () => {
  target.hasRemoteTarget = true
  cast.mockResolvedValue(true)
  await playLibraryMusic({ guid: '3' }, { resumeAt: 48 })
  expect(cast).toHaveBeenCalledWith(target, expect.any(Array), 1, 48, undefined)
  expect(play).not.toHaveBeenCalled()
})

it('ignores a stale selection and never resumes the wrong song after an album edit', async () => {
  children.mockResolvedValue([album[0]])
  await playLibraryMusic({ guid: '3' }, { resumeAt: 44, current: () => false })
  expect(play).not.toHaveBeenCalled()
  await playLibraryMusic({ guid: '3' }, { resumeAt: 44 })
  expect(play).toHaveBeenCalledWith(
    expect.objectContaining({ guid: '3' }),
    expect.any(Array),
    44,
    0,
  )
})

it('uses the supplied artist ranking and resolves the right album for each song', async () => {
  const artist = { guid: 'artist', title: 'Blue', media_type: 'ARTISTS' }
  const artistTracks = ['b', 'a'].map((id) => ({
    parent_guid: id,
    guid: 'song-' + id,
    title: 'Track ' + id,
    availability_status: 'available',
    media_type: 'SONGS',
  }))
  const queue = await resolveMusicSelection(artist, {
    children: ['a', 'b'].map((guid) => ({ guid, title: 'Album ' + guid })),
    artistTracks,
    selected: artistTracks[1],
  })
  expect(queue.map((song) => song.albumTitle)).toEqual(['Album b', 'Album a'])
  expect(children).not.toHaveBeenCalled()
})
