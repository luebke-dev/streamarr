/**
 * Registering this device's decoder capabilities with the server.
 *
 * Two things are worth testing here without a server: that the payload contains exactly the
 * fields the backend validates (it rejects unknown ones), and that the function stays quiet
 * on platforms where the browser really is the decoder.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('src/shared/utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

let nativePlayer = null
vi.mock('src/platform/nativePlayer', () => ({
  getNativePlayer: () => nativePlayer,
}))

const detectCodecCapabilities = vi.fn()
vi.mock('src/composables/usePlay', () => ({
  detectCodecCapabilities: (...args) => detectCodecCapabilities(...args),
}))

const getMyDevices = vi.fn()
const updateMyDeviceCapabilities = vi.fn()
vi.mock('src/services/deviceService', () => ({
  getMyDevices: (...args) => getMyDevices(...args),
  updateMyDeviceCapabilities: (...args) => updateMyDeviceCapabilities(...args),
}))

vi.mock('src/shared/session/deviceIdentity', () => ({
  getOrCreateDeviceId: () => 'device-1',
}))

import {
  toDeviceCapabilitiesPayload,
  registerDeviceCapabilities,
  resetDeviceCapabilityRegistration,
} from 'src/composables/useDeviceCapabilities'

const ANDROID_CAPS = {
  video_codecs: ['h264', 'h265', 'av1'],
  audio_codecs: ['aac', 'ac3'],
  containers: ['mp4', 'mkv'],
  max_resolution: '1344x2992',
  hdr_supported: true,
  source: 'android',
}

beforeEach(() => {
  nativePlayer = null
  resetDeviceCapabilityRegistration()
  detectCodecCapabilities.mockReset()
  getMyDevices.mockReset()
  updateMyDeviceCapabilities.mockReset()
})

describe('toDeviceCapabilitiesPayload', () => {
  it('sends only the fields the backend validates', () => {
    // The capabilities record is validated against a strict schema; `hdr_supported` and
    // `source` are interface facts, not device capabilities the server knows about.
    const payload = toDeviceCapabilitiesPayload(ANDROID_CAPS, { appName: 'Streamarr' })

    expect(payload).toEqual({
      supported_video_codecs: ['h264', 'h265', 'av1'],
      supported_audio_codecs: ['aac', 'ac3'],
      supported_containers: ['mp4', 'mkv'],
      max_resolution: '1344x2992',
      app_name: 'Streamarr',
    })
    expect(payload).not.toHaveProperty('hdr_supported')
    expect(payload).not.toHaveProperty('source')
  })

  it('omits an unknown resolution instead of sending null', () => {
    // `max_resolution: null` would fail validation; leaving the field out keeps whatever the
    // device registered before.
    const payload = toDeviceCapabilitiesPayload({ ...ANDROID_CAPS, max_resolution: null })

    expect(payload).not.toHaveProperty('max_resolution')
  })
})

describe('registerDeviceCapabilities', () => {
  it('only registers a browser when requested by the remote control boot hook', async () => {
    nativePlayer = null

    await expect(registerDeviceCapabilities()).resolves.toBeNull()
    expect(detectCodecCapabilities).not.toHaveBeenCalled()
    expect(updateMyDeviceCapabilities).not.toHaveBeenCalled()
  })

  it.each(['web', 'android'])(
    'advertises media and game commands together on %s',
    async (platform) => {
      nativePlayer = platform === 'web' ? null : { platform, negotiation: 'ui' }
      detectCodecCapabilities.mockResolvedValue(ANDROID_CAPS)
      getMyDevices.mockResolvedValue([
        {
          guid: 'dev-guid',
          device_id: 'device-1',
          device_info: { capabilities: { supported_commands: ['message', 'play_game'] } },
        },
      ])
      const result = await registerDeviceCapabilities({ includeWeb: true })
      expect(result.supported_commands).toEqual(
        expect.arrayContaining([
          'message',
          'play_game',
          'game_media',
          'pause',
          'resume',
          'seek',
          'stop',
          'play_queue',
          'receive_playback',
          'play_media',
          'next',
          'previous',
          'volume',
        ]),
      )
      expect(new Set(result.supported_commands).size).toBe(result.supported_commands.length)
      expect(result.supports_play_queue).toBe(true)
      expect(result.supports_volume_control).toBe(true)
      expect(result.supports_remote_play_media).toBe(true)
    },
  )

  it('registers the measured capabilities once per device', async () => {
    nativePlayer = { platform: 'android', negotiation: 'ui' }
    detectCodecCapabilities.mockResolvedValue(ANDROID_CAPS)
    getMyDevices.mockResolvedValue([
      { guid: 'dev-guid', device_id: 'device-1' },
      { guid: 'other-guid', device_id: 'device-2' },
    ])
    updateMyDeviceCapabilities.mockResolvedValue({})

    const first = await registerDeviceCapabilities({ appName: 'Streamarr' })
    const second = await registerDeviceCapabilities({ appName: 'Streamarr' })

    expect(first).toMatchObject({ supported_video_codecs: ['h264', 'h265', 'av1'] })
    expect(first.game_resolutions).toContain('auto')
    expect(first.game_resolutions).not.toContain('side-by-side')
    expect(second).toBeNull()
    // The device's own guid, not the first entry in the list.
    expect(updateMyDeviceCapabilities).toHaveBeenCalledTimes(1)
    expect(updateMyDeviceCapabilities).toHaveBeenCalledWith('dev-guid', expect.any(Object))
  })

  it('does not overwrite a correct record with an empty measurement', async () => {
    // If the shell could not answer, "this device plays nothing" would be worse than the
    // stale record it replaced.
    nativePlayer = { platform: 'android', negotiation: 'ui' }
    detectCodecCapabilities.mockResolvedValue({
      video_codecs: [],
      audio_codecs: [],
      containers: [],
      max_resolution: null,
      hdr_supported: false,
      source: 'android-unavailable',
    })

    await expect(registerDeviceCapabilities()).resolves.toBeNull()
    expect(updateMyDeviceCapabilities).not.toHaveBeenCalled()
  })
})
