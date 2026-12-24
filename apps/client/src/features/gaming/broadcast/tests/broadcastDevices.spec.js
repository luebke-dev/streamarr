import { afterEach, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { useBroadcastDevices } from 'src/features/gaming/broadcast/useBroadcastDevices'
import { twitchCommand } from 'src/features/gaming/sessions/coordinatorService'

vi.mock('src/features/gaming/sessions/coordinatorService', () => ({ twitchCommand: vi.fn() }))

let wrapper
afterEach(() => {
  wrapper?.unmount()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function setup(getUserMedia, notify) {
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } })
  let devices
  wrapper = mount({
    setup() {
      devices = useBroadcastDevices(
        () => 'game',
        () => true,
        notify,
        () => false,
      )
      return () => null
    },
  })
  return devices
}

it.each([
  ['NotAllowedError', 'deviceDenied'],
  ['OverconstrainedError', 'deviceMissing'],
  ['NotReadableError', 'deviceBusy'],
])('distinguishes local %s from a studio error', async (name, reason) => {
  const notify = vi.fn()
  const devices = setup(vi.fn().mockRejectedValue({ name }), notify)
  await devices.toggleDevice('facecam')
  expect(notify).toHaveBeenCalledWith('facecam', reason)
  expect(twitchCommand).not.toHaveBeenCalled()
  expect(devices.states.facecam).toBe('off')
})

it.each([true, false])(
  'opens the camera before requesting a ticket (preview=%s)',
  async (ready) => {
    const notify = vi.fn()
    const stop = vi.fn()
    const stream = new window.MediaStream()
    stream.getTracks = () => [{ stop }]
    stream.getAudioTracks = () => []
    const devices = setup(vi.fn().mockResolvedValue(stream), notify)
    const play = vi.spyOn(HTMLVideoElement.prototype, 'play')
    if (ready) play.mockResolvedValue()
    else play.mockRejectedValue(new Error('preview'))
    twitchCommand.mockRejectedValue(new Error('ticket'))
    await devices.toggleDevice('facecam')
    expect(notify).toHaveBeenCalledWith(
      'facecam',
      ready ? 'deviceTicketError' : 'cameraPreviewError',
    )
    expect(twitchCommand).toHaveBeenCalledTimes(ready ? 1 : 0)
    expect(stop).toHaveBeenCalledOnce()
    expect(devices.states.facecam).toBe('off')
  },
)

it.each(['retry', 'stop', 'denied'])(
  'handles a camera disconnect without reopening capture (%s)',
  async (mode) => {
    vi.useFakeTimers()
    try {
      const sockets = []
      vi.stubGlobal(
        'WebSocket',
        class {
          constructor() {
            sockets.push(this)
          }
          close = vi.fn()
          send = vi.fn()
        },
      )
      vi.spyOn(HTMLVideoElement.prototype, 'play').mockResolvedValue()
      vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({})
      const stream = new window.MediaStream()
      stream.getTracks = () => []
      stream.getAudioTracks = () => []
      const capture = vi.fn().mockResolvedValue(stream)
      const notify = vi.fn()
      const devices = setup(capture, notify)
      twitchCommand.mockResolvedValue({ ticket: 'first', url: 'wss://studio.test' })
      await devices.toggleDevice('facecam')
      sockets[0].onmessage({ data: 'ready' })
      expect(devices.states.facecam).toBe('live')
      sockets[0].onclose({ code: mode === 'denied' ? 4409 : 1006 })
      if (mode === 'stop') devices.stopAll()
      twitchCommand.mockResolvedValue({ ticket: 'second', url: 'wss://studio.test' })
      await vi.advanceTimersByTimeAsync(600)
      expect(capture).toHaveBeenCalledOnce()
      if (mode === 'retry') {
        sockets[1].onopen()
        expect(sockets[1].send).toHaveBeenCalledWith('second')
        sockets[1].onmessage({ data: 'ready' })
        sockets[0].onclose({ code: 1006 })
        expect(devices.states.facecam).toBe('live')
      } else {
        expect(twitchCommand).toHaveBeenCalledOnce()
        expect(devices.states.facecam).toBe('off')
      }
      devices.stopAll()
    } finally {
      vi.useRealTimers()
    }
  },
)

it('stops the late camera track on entering picture in picture without requesting a broadcast', async () => {
  const pending = Promise.withResolvers()
  const capture = vi.fn(() => pending.promise)
  const notify = vi.fn()
  const devices = setup(capture, notify)
  const opening = devices.toggleDevice('facecam')
  window.dispatchEvent(new Event('streamarr-stop-capture'))
  const stop = vi.fn()
  pending.resolve({ getTracks: () => [{ stop }] })
  await opening
  expect(devices.states.facecam).toBe('off')
  expect(stop).toHaveBeenCalledOnce()
  expect(notify).not.toHaveBeenCalled()
  expect(twitchCommand).not.toHaveBeenCalled()
})
