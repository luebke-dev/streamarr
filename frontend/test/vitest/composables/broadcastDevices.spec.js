import { afterEach, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { useBroadcastDevices } from 'src/composables/useBroadcastDevices'
import { twitchCommand } from 'src/services/lightraysService'

vi.mock('src/services/lightraysService', () => ({ twitchCommand: vi.fn() }))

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
