import { logger } from 'src/shared/utils/logger'
import { getOrCreateDeviceId } from 'src/shared/session/deviceIdentity'
import { gameResolutionValues } from 'src/shared/devices/gameCapabilities'
import { remoteCapabilities } from 'src/shared/devices/onlineDevices'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { detectCodecCapabilities } from 'src/composables/usePlay'
import { getMyDevices, updateMyDeviceCapabilities } from 'src/services/deviceService'

/**
 * Tells the server what this device can decode.
 *
 * The play request already carries the codecs as query parameters, so a playback is decided
 * correctly without this. What it adds is the *device's* own record: the device list, remote
 * control and any later decision that looks at `device_info.capabilities` would otherwise
 * keep describing whatever the client claimed at login — for the web build, a browser; for
 * the apps, nothing at all.
 *
 * The desktop shell registers its codecs and remote commands together at login.
 *
 * Returns the registered payload, or `null` when there is nothing to report (web build, no
 * player, no matching device). Never throws — a missing registration must not stop a film,
 * and every failure here is a bookkeeping problem.
 */

/** Runs at most once per session per device; a second call is a no-op. */
let reportedForDevice = null

/**
 * Maps the frontend's capability shape onto the fields the backend accepts.
 *
 * `device_capabilities` validates strictly: unknown properties are rejected, and the field
 * names are snake_case while `detectCodecCapabilities` speaks the same snake_case the play
 * request uses. The mapping is explicit rather than a spread so a new local field cannot
 * make the request fail validation.
 */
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

export async function registerDeviceCapabilities({ appName = 'Streamarr', appVersion = null, includeWeb = false } = {}) {
  const player = getNativePlayer()
  if ((!player && !includeWeb) || player?.platform === 'desktop') return null

  try {
    const deviceId = getOrCreateDeviceId()
    if (reportedForDevice === deviceId) return null
    const capabilities = await detectCodecCapabilities()
    // An empty set means the shell could not answer. Registering that would replace a
    // previously correct record with "this device plays nothing", which is worse than
    // leaving the old one alone.
    if (!capabilities.video_codecs?.length) {
      logger.debug('Geräte-Capabilities unbekannt — keine Registrierung.')
      return null
    }

    const devices = await getMyDevices()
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
      ...toDeviceCapabilitiesPayload(capabilities, { appName, appVersion }),
      game_resolutions: gameResolutionValues({ android: player?.platform === 'android' }),
      ...remoteCapabilities({ browser: !player, commands: previous.supported_commands ?? [] }),
    }
    await updateMyDeviceCapabilities(own.guid, payload)
    reportedForDevice = deviceId
    return payload
  } catch (error) {
    logger.warn('Geräte-Capabilities konnten nicht registriert werden:', error)
    return null
  }
}

/** For tests: forgets that a registration already happened. */
export function resetDeviceCapabilityRegistration() {
  reportedForDevice = null
}
