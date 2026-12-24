import { logger } from 'src/shared/utils/logger'
import { getOrCreateDeviceId } from 'src/shared/session/deviceIdentity'
import { gameResolutionValues } from 'src/shared/devices/gameCapabilities'
import { remoteCapabilities } from 'src/shared/devices/onlineDevices'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { getCodecCapabilities } from 'src/platform/capabilities'
import { getMyDevices, updateMyDeviceCapabilities } from 'src/shared/devices/deviceApi'

// A login and the first playback can race. Only publish once per session.
// Invalidate any measurements in flight on logout or an account switch.
let registration = null

// The API rejects diagnostic fields from a decoder probe.
export function toDeviceCapabilitiesPayload(capabilities, { appName, appVersion } = {}) {
  const payload = {
    supported_video_codecs: capabilities?.video_codecs ?? [],
    supported_audio_codecs: capabilities?.audio_codecs ?? [],
    supported_containers: capabilities?.containers ?? [],
  }
  if (capabilities?.max_resolution) {
    payload.max_resolution = capabilities.max_resolution
  }
  if (appName) payload.app_name = appName
  if (appVersion) payload.app_version = appVersion
  return payload
}

export async function registerDeviceCapabilities({ appName, appVersion, includeWeb = false } = {}) {
  let attempt
  let saved = false
  try {
    const player = getNativePlayer()
    if (!player && !includeWeb) return null
    const deviceId = getOrCreateDeviceId()
    if (registration?.deviceId === deviceId) return null
    attempt = { deviceId }
    registration = attempt
    const capabilities = await getCodecCapabilities()
    // An empty set means the shell could not answer. Registering that would replace a
    // previously correct record with "this device plays nothing", which is worse than
    // leaving the old one alone.
    if (registration !== attempt) return null
    if (!capabilities.video_codecs?.length) {
      logger.debug('Geräte-Capabilities unbekannt — keine Registrierung.')
      return null
    }

    const devices = await getMyDevices()
    if (registration !== attempt) return null
    const own = devices.find((device) => device.device_id === deviceId)
    if (!own?.guid) {
      // The device is created by the login request; if it is not listed yet, the next
      // playback will find it. Not an error.
      logger.debug('Eigenes Gerät nicht in der Geräteliste gefunden — Registrierung später.')
      return null
    }

    const previous = own.device_info?.capabilities ?? {}
    const payload = {
      ...previous,
      ...toDeviceCapabilitiesPayload(capabilities, {
        appName: appName ?? capabilities.app_name ?? 'Streamarr',
        appVersion: appVersion ?? capabilities.app_version,
      }),
      game_resolutions: gameResolutionValues({ android: player?.platform === 'android', desktop: player?.platform === 'desktop' }),
      ...remoteCapabilities({ browser: !player, commands: previous.supported_commands ?? [] }),
    }
    await updateMyDeviceCapabilities(own.guid, payload)
    saved = true
    return payload
  } catch (error) {
    logger.warn('Geräte-Capabilities konnten nicht registriert werden:', error)
    return null
  } finally {
    if (attempt && !saved && registration === attempt) registration = null
  }
}

export function resetDeviceCapabilityRegistration() {
  registration = null
}
