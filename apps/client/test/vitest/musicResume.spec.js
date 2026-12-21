import { beforeEach, expect, it, vi } from 'vitest'
import { playLibraryMusic } from 'src/services/musicPlayback'

const { play, cast, target, load, children } = vi.hoisted(() => ({
  play: vi.fn(),
  cast: vi.fn(),
  target: { hasRemoteTarget: false },
  load: vi.fn(),
  children: vi.fn(),
}))
vi.mock('src/stores/audioPlayer', () => ({ useAudioPlayerStore: () => ({ play }) }))
vi.mock('src/stores/remoteControl', () => ({ useRemoteControlStore: () => target }))
vi.mock('src/services/mediaService', () => ({ loadMediaItem: load, loadMediaChildren: children }))
vi.mock('src/composables/useMediaCastPlayback', () => ({ playRemoteMusicQueue: cast }))
vi.mock('src/composables/useMediaFormatters', () => ({ getMediaImageUrl: () => null }))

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
  load.mockResolvedValue(album[2])
  children.mockResolvedValue([...album].reverse())
  target.hasRemoteTarget = false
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
  expect(cast).toHaveBeenCalledWith(target, expect.any(Array), 1, 48)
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
