/**
 * Codec capability detection — which decoder is asked, and why that matters.
 *
 * On desktop, mpv decodes the video.
 * Probing `navigator.mediaCapabilities` there answers a question about a
 * decoder that never runs, and it answers it wrongly — the webview's HDR verdict reflects
 * WebKitGTK, not the machine.
 *
 * That is the defect these tests pin down (plan task 2.10). The probe now asks the shell
 * on the desktop and keeps the browser path for the web build, where the browser really is
 * the decoder.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('src/shared/utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))

let desktop = false
let android = false
vi.mock('src/platform/runtime', () => ({
  isDesktopApp: () => desktop,
  isAndroidApp: () => android,
}))

// The module caches its result for the session, so each test needs a fresh copy.
async function freshModule() {
  vi.resetModules()
  return import('src/platform/capabilities')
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
      video_codecs: ['h264', 'h265'],
      audio_codecs: ['aac', 'ac3'],
      containers: ['mkv'],
      max_resolution: '4k',
      hdr_supported: true,
      source: 'shell',
    })

    const { getCodecCapabilities } = await freshModule()
    const caps = await getCodecCapabilities()

    expect(invoke).toHaveBeenCalledWith('capabilities')
    expect(caps.video_codecs).toEqual(['h264', 'h265'])
    expect(caps.audio_codecs).toEqual(['aac', 'ac3'])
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

    const { getCodecCapabilities } = await freshModule()
    const caps = await getCodecCapabilities()

    expect(caps.source).toBe('shell-unavailable')
    expect(caps.hdr_supported).toBe(false)
    expect(caps.video_codecs).toEqual([])
    invoke.mockResolvedValueOnce({
      video_codecs: ['av1'],
      audio_codecs: ['aac'],
      containers: [],
      source: 'shell',
      max_resolution: null,
      hdr_supported: false,
    })
    expect((await getCodecCapabilities()).video_codecs).toEqual(['av1'])
  })

  it('checks a concrete VP9 profile when Chromium can play a WebM file', async () => {
    const decodingInfo = vi.fn(async ({ video }) => ({
      supported: video?.contentType === 'video/webm; codecs="vp09.00.40.08"',
    }))
    vi.stubGlobal('MediaSource', { isTypeSupported: (mime) => mime.includes('video/webm') })
    vi.stubGlobal('navigator', { mediaCapabilities: { decodingInfo } })
    try {
      const { getCodecCapabilities } = await freshModule()
      const caps = await getCodecCapabilities()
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

    const { getCodecCapabilities } = await freshModule()
    const caps = await getCodecCapabilities()

    expect(caps.source).toBe('browser')
  })

  it('does not touch the Tauri API on the web build', async () => {
    // The web build must not depend on a native command that does not exist there.
    desktop = false
    const { invoke } = await import('@tauri-apps/api/core')

    const { getCodecCapabilities } = await freshModule()
    await getCodecCapabilities()

    expect(invoke).not.toHaveBeenCalled()
  })

  it('caches the result for the session', async () => {
    // Detection runs several probes; repeating it on every dialog opening would be
    // pointless work.
    desktop = true
    const { invoke } = await import('@tauri-apps/api/core')
    invoke.mockResolvedValue({
      video_codecs: ['h264'],
      audio_codecs: ['aac'],
      containers: [],
      max_resolution: '1080p',
      hdr_supported: false,
      source: 'shell',
    })

    const { getCodecCapabilities } = await freshModule()
    await Promise.all([getCodecCapabilities(), getCodecCapabilities()])
    await getCodecCapabilities()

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
        video_codecs: ['h264', 'h265', 'av1'],
        audio_codecs: ['aac', 'ac3'],
        containers: ['mp4', 'mkv'],
        max_resolution: '1080p',
        hdr_supported: true,
        source: 'android',
      }),
    }

    // The module registry is reset so the factory and the composable share one instance.
    vi.resetModules()
    const { setNativePlayerFactory } = await import('src/platform/nativePlayer')
    setNativePlayerFactory(() => adapter)
    const { getCodecCapabilities } = await import('src/platform/capabilities')

    const caps = await getCodecCapabilities()

    expect(adapter.capabilities).toHaveBeenCalled()
    expect(caps.video_codecs).toContain('h265')
    expect(caps.containers).toContain('mkv')
    expect(caps.source).toBe('android')
    expect(caps.hdr_supported).toBe(true)
    expect(caps.max_resolution).toBe('1080p')
  })

  it('does not pretend to know the device when no Android player is there', async () => {
    // Same rule as the desktop: an empty answer beats a browser guess that would claim
    // codecs the player may not have.
    android = true

    const { getCodecCapabilities } = await freshModule()
    const caps = await getCodecCapabilities()

    expect(caps.source).toBe('android-unavailable')
    expect(caps.video_codecs).toEqual([])
  })
})
