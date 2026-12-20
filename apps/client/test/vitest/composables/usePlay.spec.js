/**
 * Codec capability detection — which decoder is asked, and why that matters.
 *
 * On the desktop the webview does not decode anything: mpv does, in its own process
 * (ADR 001). Probing `navigator.mediaCapabilities` there answers a question about a
 * decoder that never runs, and it answers it wrongly — the webview's HDR verdict reflects
 * WebKitGTK, not the machine.
 *
 * That is the defect these tests pin down (plan task 2.10). The probe now asks the shell
 * on the desktop and keeps the browser path for the web build, where the browser really is
 * the decoder.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('boot/axios', () => ({ api: {} }))
vi.mock('src/utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))

let desktop = false
let android = false
vi.mock('src/utils/desktopPlatform', () => ({
  isDesktopApp: () => desktop,
  isAndroidApp: () => android,
}))

// The module caches its result for the session, so each test needs a fresh copy.
async function freshModule() {
  vi.resetModules()
  return import('src/composables/usePlay')
}

describe('codec capability detection', () => {
  beforeEach(() => {
    desktop = false
    android = false
    vi.clearAllMocks()
  })

  it('asks the shell on the desktop, not the browser', async () => {
    // The whole point: the browser is not the decoder here.
    desktop = true
    const { invoke } = await import('@tauri-apps/api/core')
    invoke.mockResolvedValue({
      videoCodecs: ['h264', 'h265'],
      audioCodecs: ['aac', 'ac3'],
      containers: ['mkv'],
      maxResolution: '4k',
      supportsHdr: true,
    })

    const { detectCodecCapabilities } = await freshModule()
    const caps = await detectCodecCapabilities()

    expect(invoke).toHaveBeenCalledWith('capabilities')
    expect(caps.max_resolution).toBe('4k')
    expect(caps.hdr_supported).toBe(true)
    expect(caps.source).toBe('shell')
  })

  it('does not fall back to the browser probe when the shell cannot answer', async () => {
    // Falling through would produce a confidently wrong answer — the dialog would claim
    // HDR support based on the webview while the machine's own player said otherwise.
    // An empty set is honest; the dialog shows it as unknown.
    desktop = true
    const { invoke } = await import('@tauri-apps/api/core')
    invoke.mockRejectedValue(new Error('Shell nicht erreichbar'))

    const { detectCodecCapabilities } = await freshModule()
    const caps = await detectCodecCapabilities()

    expect(caps.source).toBe('shell-unavailable')
    expect(caps.hdr_supported).toBe(false)
    expect(caps.video_codecs).toEqual([])
  })

  it('checks a concrete VP9 profile when Chromium can play a WebM file', async () => {
    const decodingInfo = vi.fn(async ({ video }) => ({
      supported: video?.contentType === 'video/webm; codecs="vp09.00.40.08"',
    }))
    vi.stubGlobal('MediaSource', { isTypeSupported: (mime) => mime.includes('video/webm') })
    vi.stubGlobal('navigator', { mediaCapabilities: { decodingInfo } })
    try {
      const { detectCodecCapabilities } = await freshModule()
      const caps = await detectCodecCapabilities()
      expect(caps.video_codecs).toContain('vp9')
      expect(caps.containers).toContain('webm')
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('marks the browser result as coming from the browser', async () => {
    // The web build keeps its existing probe. Labelling the result makes the origin of
    // every value visible, so a bug report can tell a measurement from a guess.
    desktop = false

    const { detectCodecCapabilities } = await freshModule()
    const caps = await detectCodecCapabilities()

    expect(caps.source).toBe('browser')
  })

  it('does not touch the Tauri API on the web build', async () => {
    // The web build must not depend on a native command that does not exist there.
    desktop = false
    const { invoke } = await import('@tauri-apps/api/core')

    const { detectCodecCapabilities } = await freshModule()
    await detectCodecCapabilities()

    expect(invoke).not.toHaveBeenCalled()
  })

  it('caches the result for the session', async () => {
    // Detection runs several probes; repeating it on every dialog opening would be
    // pointless work.
    desktop = true
    const { invoke } = await import('@tauri-apps/api/core')
    invoke.mockResolvedValue({ videoCodecs: ['h264'], supportsHdr: false })

    const { detectCodecCapabilities } = await freshModule()
    await detectCodecCapabilities()
    await detectCodecCapabilities()

    expect(invoke).toHaveBeenCalledTimes(1)
  })

  it('asks the Android player, not the browser, on a phone', async () => {
    // The device decodes through Media3 and MediaCodec; Chromium's answer would describe a
    // decoder that never runs — and would hide that the phone handles HEVC.
    android = true
    const adapter = {
      platform: 'android',
      negotiation: 'ui',
      capabilities: vi.fn().mockResolvedValue({
        videoCodecs: ['h264', 'h265', 'av1'],
        audioCodecs: ['aac', 'ac3'],
        containers: ['mp4', 'mkv'],
        maxResolution: '1344x2992',
        supportsHdr: true,
        source: 'android',
      }),
    }

    // The module registry is reset so the factory and the composable share one instance.
    vi.resetModules()
    const { setNativePlayerFactory } = await import('src/services/nativePlayer')
    setNativePlayerFactory(() => adapter)
    const { detectCodecCapabilities } = await import('src/composables/usePlay')

    const caps = await detectCodecCapabilities()

    expect(adapter.capabilities).toHaveBeenCalled()
    expect(caps.video_codecs).toContain('h265')
    expect(caps.containers).toContain('mkv')
    expect(caps.source).toBe('android')
  })

  it('does not pretend to know the device when no Android player is there', async () => {
    // Same rule as the desktop: an empty answer beats a browser guess that would claim
    // codecs the player may not have.
    android = true

    const { detectCodecCapabilities } = await freshModule()
    const caps = await detectCodecCapabilities()

    expect(caps.source).toBe('android-unavailable')
    expect(caps.video_codecs).toEqual([])
  })
})

it('resolves HLS, direct files and music against the live route even after launch', async () => {
  const { getPlaylistUrl, getDirectFileUrl, getAudioFileUrl } = await freshModule()
  const { linkRoute, setServerUrl, SERVER_URL_KEY } = await import('src/utils/authStorage')
  const local = 'https://home.test/'
  const remote = 'https://remote.test'
  try {
    setServerUrl(local)
    expect(getPlaylistUrl('session', 'a+b')).toBe(
      'https://home.test/api/stream/session/playlist.m3u8?token=a%2Bb',
    )
    linkRoute.value = { local, remote }
    expect(getPlaylistUrl('session', 'a+b')).toBe(
      remote + '/api/stream/session/playlist.m3u8?token=a%2Bb',
    )
    expect(getDirectFileUrl('a+b')).toBe(remote + '/api/stream/file?token=a%2Bb')
    expect(getAudioFileUrl('a+b')).toBe(remote + '/api/stream/audio/file?token=a%2Bb')
    linkRoute.value = null
    expect(getDirectFileUrl('a+b')).toBe('https://home.test/api/stream/file?token=a%2Bb')
  } finally {
    linkRoute.value = null
    localStorage.removeItem(SERVER_URL_KEY)
  }
})
