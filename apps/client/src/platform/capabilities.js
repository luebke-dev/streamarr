import { logger } from 'src/shared/utils/logger'
import { getNativePlayer } from './nativePlayer'
import { isDesktopApp, isAndroidApp } from './runtime'
import { browserCapabilities, browserFileCodecs } from './web/codecs'

let measurement

async function measure() {
  const desktop = isDesktopApp()
  if (!desktop && !isAndroidApp()) return browserCapabilities()
  const source = desktop ? 'shell' : 'android'
  try {
    const result = await getNativePlayer()?.capabilities?.()
    if (
      result?.source !== source ||
      !Array.isArray(result.video_codecs) ||
      !Array.isArray(result.audio_codecs) ||
      !Array.isArray(result.containers) ||
      typeof result.hdr_supported !== 'boolean' ||
      !(result.max_resolution === null || typeof result.max_resolution === 'string')
    )
      throw new Error('Invalid native decoder capabilities')
    return result
  } catch (error) {
    // The WebView is not the native decoder. Leave this unknown and allow
    // the next call to retry if the native surface wasn't ready at startup.
    logger.warn('Native decoder capabilities unavailable', source, error)
    return {
      video_codecs: [],
      audio_codecs: [],
      containers: [],
      max_resolution: null,
      hdr_supported: false,
      source: source + '-unavailable',
    }
  }
}

export function getCodecCapabilities() {
  if (!measurement) {
    measurement = measure().then(
      (result) => {
        if (result.source.endsWith('-unavailable')) measurement = undefined
        return result
      },
      (error) => {
        measurement = undefined
        throw error
      },
    )
  }
  return measurement
}

export function fileCodecs() {
  return isDesktopApp() || isAndroidApp() ? getCodecCapabilities() : browserFileCodecs()
}
