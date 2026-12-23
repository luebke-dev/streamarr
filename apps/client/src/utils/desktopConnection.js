import { isServerAddress } from 'src/utils/serverAddress'
import { invoke } from '@tauri-apps/api/core'
import { isDesktopApp } from 'src/utils/desktopPlatform'
import { clearAuthTokens, setServerUrl } from 'src/utils/authStorage'
import { setLocalStorageItem } from 'src/utils/storageQuota'
import { DEVICE_ID_KEY } from 'src/utils/deviceIdentity'
import { gameCommands, gameResolutionValues } from './gamePreferences'

let offlineIdentity
export function desktopOfflineOwner() {
  return offlineIdentity?.exp * 1000 > Date.now() ? offlineIdentity.owner : null
}
export async function synchronizeDesktopConnection() {
  if (!isDesktopApp()) return null
  const connection = await invoke('desktop_connection')
  if (!isServerAddress(connection.server_url)) {
    offlineIdentity = null
    setServerUrl('')
    throw new Error('Desktop server requires HTTPS')
  }
  if (
    typeof connection.device_id !== 'string' ||
    !connection.device_id ||
    connection.device_id.length > 128
  ) {
    throw new Error('Invalid desktop connection metadata')
  }
  offlineIdentity = connection.offline
  setServerUrl(connection.server_url.replace(/\/+$/, ''))
  setLocalStorageItem(DEVICE_ID_KEY, connection.device_id)
  return connection
}

// A scanned address never changes the server or TLS settings of a saved profile.
export async function selectPairingProfile(server) {
  if (!isServerAddress(server)) throw new Error('Desktop server requires HTTPS')
  const profiles = await invoke('list_profiles')
  const previous = profiles.find((p) => p.is_active)
  const existing = profiles.find((p) => p.server_url.replace(/\/+$/, '') === server)
  if (existing?.is_active) return
  const target =
    existing ||
    (await invoke('save_profile', {
      name: new URL(server).host,
      serverUrl: server,
    }))
  async function rollback() {
    if (previous && isServerAddress(previous.server_url))
      await invoke('set_active_profile', { id: previous.id })
    if (!existing) await invoke('delete_profile', { id: target.id })
    if (previous && isServerAddress(previous.server_url)) await synchronizeDesktopConnection()
  }
  try {
    await invoke('set_active_profile', { id: target.id })
    clearAuthTokens()
    const connection = await synchronizeDesktopConnection()
    if (connection?.server_url.replace(/\/+$/, '') !== server) throw new Error('Server mismatch')
    return rollback
  } catch (error) {
    await rollback()
    throw error
  }
}

export async function registerDesktopControls(api) {
  const connection = await invoke('desktop_connection')
  const devices = (await api.get('/api/devices/me')).data.items || []
  const device = devices.find((item) => item.device_id === connection.device_id)
  if (!device) throw new Error('Native desktop device is not registered')
  const path = `/api/devices/me/${device.guid}/capabilities`
  const current = { ...(await api.get(path)).data }
  delete current.device_guid
  delete current.device_id
  const measured = await invoke('capabilities')
  return api.put(path, {
    ...current,
    game_resolutions: gameResolutionValues({ desktop: true }),
    supported_commands: [
      'play',
      'play_media',
      'play_command',
      'play_queue',
      'receive_playback',
      'playback_options',
      ...gameCommands,
      'pause',
      'resume',
      'stop',
      'seek',
      'volume',
      'next',
      'previous',
      'skip_forward',
      'skip_backward',
    ],
    supported_video_codecs: measured.video_codecs,
    supported_audio_codecs: measured.audio_codecs,
    supported_containers: measured.containers,
    max_resolution: measured.max_resolution,
    supports_media_control: true,
    supports_remote_play_media: true,
    supports_volume_control: true,
    supports_play_queue: true,
    app_name: measured.app_name,
    app_version: measured.app_version,
  })
}
