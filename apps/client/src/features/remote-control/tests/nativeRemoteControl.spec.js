import { describe, it, expect, vi } from 'vitest'
import { applyNativeRemoteCommand } from 'src/features/remote-control/useRemoteControlReceiver'

describe('native remote control', () => {
  const player = () => ({ setPaused: vi.fn(), stop: vi.fn(), seek: vi.fn(), setTrackProperty: vi.fn() })
  it('pauses and resumes native playback', async () => {
    const p = player()
    await applyNativeRemoteCommand(p, 'pause')
    await applyNativeRemoteCommand(p, 'resume')
    expect(p.setPaused.mock.calls).toEqual([[true], [false]])
  })
  it('seeks absolutely and skips relatively', async () => {
    const p = player()
    await applyNativeRemoteCommand(p, 'seek', { position: 42 })
    await applyNativeRemoteCommand(p, 'skip_backward', { seconds: 10 })
    expect(p.seek.mock.calls).toEqual([[42, false], [-10, true]])
  })
  it('rejects invalid seeks and clamps the native volume', async () => {
    const p = player()
    expect(await applyNativeRemoteCommand(p, 'seek', { position: -1 })).toBe(false)
    expect(await applyNativeRemoteCommand(p, 'seek', { position: NaN })).toBe(false)
    expect(p.seek).not.toHaveBeenCalled()
    await applyNativeRemoteCommand(p, 'volume', { level: 2 })
    expect(p.setTrackProperty).toHaveBeenCalledWith('volume', 100)
  })
  it('stops through the native player and does not invent unsupported commands', async () => {
    const p = player()
    expect(await applyNativeRemoteCommand(p, 'stop')).toBe(true)
    expect(p.stop).toHaveBeenCalledOnce()
    expect(await applyNativeRemoteCommand(p, 'bogus')).toBe(false)
  })
})
