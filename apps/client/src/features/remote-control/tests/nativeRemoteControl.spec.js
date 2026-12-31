import { describe, it, expect, vi } from 'vitest'
import { controlVideo } from '../videoRemote'

describe('video remote control', () => {
  function nativeControls() {
    const native = { setPaused: vi.fn(), stop: vi.fn(), seek: vi.fn(), setTrackProperty: vi.fn() }
    return { native, onNativeVolume: vi.fn(), router: { back: vi.fn() } }
  }

  it('pauses, resumes and stops native playback', async () => {
    const controls = nativeControls()
    await controlVideo(controls, 'pause')
    await controlVideo(controls, 'resume')
    await controlVideo(controls, 'stop')
    expect(controls.native.setPaused.mock.calls).toEqual([[true], [false]])
    expect(controls.native.stop).toHaveBeenCalledOnce()
    expect(controls.router.back).toHaveBeenCalledOnce()
  })

  it('seeks absolutely and skips relatively on native surfaces', async () => {
    const controls = nativeControls()
    await controlVideo(controls, 'seek', { position: 42 })
    await controlVideo(controls, 'skip_backward', { seconds: 10 })
    await controlVideo(controls, 'skip_forward', { seconds: -1 })
    expect(controls.native.seek.mock.calls).toEqual([
      [42, false],
      [-10, true],
      [10, true],
    ])
  })

  it('rejects invalid seeks, unsupported mute and unknown native commands', async () => {
    const controls = nativeControls()
    for (const position of [-1, NaN, '12']) await controlVideo(controls, 'seek', { position })
    await controlVideo(controls, 'mute')
    await controlVideo(controls, 'bogus')
    for (const action of Object.values(controls.native)) expect(action).not.toHaveBeenCalled()
  })

  it('keeps the native overlay and decoder at the same clamped volume', async () => {
    const controls = nativeControls()
    await controlVideo(controls, 'volume', { level: 2 })
    expect(controls.native.setTrackProperty).toHaveBeenCalledExactlyOnceWith('volume', 100)
    expect(controls.onNativeVolume).toHaveBeenCalledExactlyOnceWith(1)
  })

  it.each([
    [100, 25],
    [70, 55],
  ])('skips on the absolute timeline of a %i s web stream', async (length, expected) => {
    const web = { currentTime: () => 15, duration: () => length }
    const onSeek = vi.fn()
    await controlVideo({ web, onSeek, offset: 30, duration: 100 }, 'skip_forward')
    expect(onSeek).toHaveBeenCalledExactlyOnceWith(expected)
  })

  it('uses the web player only while it is available', async () => {
    const web = { muted: vi.fn(() => false), volume: vi.fn(), isDisposed: vi.fn(() => false) }
    const onSeek = vi.fn()
    await controlVideo({ web, onSeek }, 'volume', { level: -1 })
    await controlVideo({ web, onSeek }, 'mute')
    web.isDisposed.mockReturnValue(true)
    await controlVideo({ web, onSeek }, 'seek', { position: 12 })
    expect(web.volume).toHaveBeenCalledExactlyOnceWith(0)
    expect(web.muted).toHaveBeenLastCalledWith(true)
    expect(onSeek).not.toHaveBeenCalled()
  })
})
