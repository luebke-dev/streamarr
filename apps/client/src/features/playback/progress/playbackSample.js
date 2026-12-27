import { toRaw } from 'vue'
import { isAndroidApp, isDesktopApp, isIosApp } from 'src/platform/runtime'

// Never attach a player, stream response, endpoint or device identifier to history.
function size(width, height) {
  const x = Math.round(width)
  const y = Math.round(height)
  if (x > 0 && y > 0 && Math.max(x, y) <= 32768) return `${x}x${y}`
}

function clientKind() {
  if (isDesktopApp()) return 'desktop'
  if (isAndroidApp()) return 'android'
  if (isIosApp()) return 'ios'
  return 'browser'
}

export function clientSample(network) {
  const { width, height } = globalThis.screen || {}
  const ratio = globalThis.devicePixelRatio || 1
  const type = network ?? globalThis.navigator?.connection?.type
  return {
    client: clientKind(),
    display_resolution: size(width * ratio, height * ratio),
    network: ['wifi', 'ethernet', 'cellular'].includes(type) ? type : undefined,
  }
}

function codec(output, input) {
  const value = !output || output === 'copy' ? input : output
  return typeof value === 'string' && /^[a-z0-9._-]{1,32}$/i.test(value) ? value : undefined
}

export function videoSample(info, method, player) {
  const source = info?.source_file
  const transcode = method === 'transcode' || method === 'direct_stream'
  const output = transcode ? info?.transcoding : null
  const outputSize = /^(\d+)[x×:](\d+)$/.exec(output?.resolution || '')
  const decoded = !player?.isDisposed?.() && size(player?.videoWidth?.(), player?.videoHeight?.())
  return {
    ...clientSample(),
    method: ['direct_play', 'direct_stream', 'transcode', 'offline'].includes(method)
      ? method
      : undefined,
    stream_resolution:
      decoded ||
      (outputSize
        ? size(outputSize[1], outputSize[2])
        : !output?.resolution
          ? size(source?.width, source?.height)
          : undefined),
    video_codec: codec(output?.video_codec, source?.video_codec),
    audio_codec: codec(output?.audio_codec, source?.audio_codec),
  }
}

// A preload must not change the playing song's telemetry. Bind only the
// delivery method and codec to the queued track, never its URL or token.
const audioSources = new WeakMap()

export function describeAudio(track, playback) {
  audioSources.set(toRaw(track), {
    method: !playback ? 'offline' : playback.audio_only ? 'audio' : 'transcode',
    audio_codec: codec(playback?.transcoding?.audio_codec, playback?.audio_codec),
  })
}

export function audioSample(track) {
  return { ...clientSample(), ...audioSources.get(toRaw(track)) }
}

export function gameSample(stats) {
  return {
    ...clientSample(stats?.cellular ? 'cellular' : stats?.network),
    connection: ['direct', 'turn'].includes(stats?.route) ? stats.route : undefined,
    audio_codec: codec(stats?.audioCodec),
  }
}
