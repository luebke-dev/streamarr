import { logger } from 'src/shared/utils/logger'

const avc = 'video/mp4; codecs="avc1.42E01E"'
const hd = 'video/mp4; codecs="avc1.640028"'
const vp9 = 'video/webm; codecs="vp9"'
const aac = 'audio/mp4; codecs="mp4a.40.2"'
const mp3 = 'audio/mpeg'
const opus = 'audio/webm; codecs="opus"'
const flac = 'audio/flac'

// Direct file support for release scoring is different from what a browser
// accepts in an HLS segment. For example, HEVC in MP4 does not imply HEVC in TS.
const files = {
  video: {
    h264: [avc],
    h265: ['video/mp4; codecs="hev1.1.6.L93.90"', 'video/mp4; codecs="hvc1.1.6.L93.90"'],
    av1: ['video/mp4; codecs="av01.0.04M.08"', 'video/webm; codecs="av01"'],
    vp9: [vp9],
    vp8: ['video/webm; codecs="vp8"'],
  },
  audio: {
    aac: [aac],
    mp3: [mp3],
    opus: ['audio/ogg; codecs="opus"', opus],
    vorbis: ['audio/ogg; codecs="vorbis"'],
    ac3: ['audio/ac3', 'audio/mp4; codecs="ac-3"'],
    eac3: ['audio/eac3', 'audio/mp4; codecs="ec-3"'],
    flac: [flac],
  },
}

export function browserFileCodecs() {
  const supported = (kind) => {
    const player = document.createElement(kind)
    return Object.keys(files[kind]).filter((codec) =>
      files[kind][codec].some((type) => player.canPlayType?.(type)),
    )
  }
  return { video_codecs: supported('video'), audio_codecs: supported('audio') }
}

const videos = [
  { codec: 'h264', types: ['video/mp2t; codecs="avc1.640028"', hd], probe: hd },
  { codec: 'h265', types: ['video/mp2t; codecs="hvc1.1.6.L120.90"'] },
  // Chromium requires a complete profile, level and bit depth.
  { codec: 'vp9', types: [vp9], probe: 'video/webm; codecs="vp09.00.40.08"' },
  { codec: 'av1', types: ['video/mp4; codecs="av01.0.08M.08"'] },
]
const audio = { aac, mp3, opus, flac }
const containers = { mp4: avc, webm: vp9, ogg: 'video/ogg; codecs="theora"', m4a: aac, mp3, flac }
const resolutions = [
  ['4k', 3840, 2160],
  ['1080p', 1920, 1080],
  ['720p', 1280, 720],
]
const supportsSource = (type) => Boolean(globalThis.MediaSource?.isTypeSupported?.(type))

export async function browserCapabilities() {
  const capabilities = {
    video_codecs: [],
    audio_codecs: [],
    containers: [],
    max_resolution: null,
    hdr_supported: false,
    source: 'browser',
  }
  const media = navigator.mediaCapabilities
  const canProbe = typeof media?.decodingInfo === 'function'
  const videoProbe = (contentType, settings = {}) =>
    media.decodingInfo({
      type: 'media-source',
      video: {
        contentType,
        width: 1920,
        height: 1080,
        bitrate: 5000000,
        framerate: 30,
        ...settings,
      },
    })
  for (const { codec, types, probe } of videos) {
    if (!types.some(supportsSource)) continue
    try {
      if (canProbe && !(await videoProbe(probe ?? types[0])).supported) continue
    } catch (error) {
      // A rejected probe does not invalidate a positive MediaSource check.
      logger.debug('Video codec probe unavailable', codec, error)
    }
    capabilities.video_codecs.push(codec)
  }
  for (const [codec, contentType] of Object.entries(audio)) {
    try {
      const supported = canProbe
        ? (
            await media.decodingInfo({
              type: 'media-source',
              audio: {
                contentType,
                channels: 2,
                bitrate: codec === 'flac' ? 1000000 : 128000,
                samplerate: 48000,
              },
            })
          ).supported
        : supportsSource(contentType)
      if (supported) capabilities.audio_codecs.push(codec)
    } catch (error) {
      logger.debug('Audio codec probe unavailable', codec, error)
    }
  }
  const elements = {
    video: document.createElement('video'),
    audio: document.createElement('audio'),
  }
  for (const [name, type] of Object.entries(containers)) {
    if (supportsSource(type) || elements[type.split('/')[0]].canPlayType?.(type))
      capabilities.containers.push(name)
  }
  if (canProbe) {
    for (const [label, width, height] of resolutions) {
      try {
        const result = await videoProbe(hd, { width, height, bitrate: 10000000 })
        if (result.supported && result.smooth) {
          capabilities.max_resolution = label
          break
        }
      } catch (error) {
        logger.debug('Resolution probe unavailable', label, error)
      }
    }
    try {
      const hdr = await videoProbe('video/mp4; codecs="hvc1.2.4.L120.90"', {
        bitrate: 10000000,
        transferFunction: 'pq',
      })
      capabilities.hdr_supported = Boolean(hdr.supported)
    } catch (error) {
      logger.debug('HDR probe unavailable', error)
    }
  }
  // Baseline formats for browser playback on devices without complete probes.
  for (const [field, baseline] of [
    ['video_codecs', 'h264'],
    ['audio_codecs', 'aac'],
    ['containers', 'mp4'],
  ]) {
    if (!capabilities[field].includes(baseline)) capabilities[field].unshift(baseline)
  }
  return capabilities
}
