import { gameCommands } from 'src/features/gaming/sessions/gamePreferences'

// The web and native video players share these controls. Mute is handled by Video.js.
export const videoCommands = [
  'play',
  'play_media',
  'play_command',
  'playback_options',
  'pause',
  'resume',
  'stop',
  'seek',
  'volume',
  'next',
  'previous',
  'skip_forward',
  'skip_backward',
]

export function remoteCapabilities({ browser = false, commands = [] } = {}) {
  const supported = new Set([
    ...commands,
    ...videoCommands,
    'play_queue',
    'receive_playback',
    ...gameCommands,
  ])
  if (browser) supported.add('mute')
  return {
    supported_commands: [...supported],
    supports_media_control: true,
    supports_remote_play_media: true,
    supports_volume_control: true,
    supports_play_queue: true,
  }
}

export function watchDeviceRecovery(ws, refresh) {
  ws.onReconnected(refresh)
  document.addEventListener('visibilitychange', refresh)
  window.addEventListener('online', refresh)
  return () => {
    window.removeEventListener('online', refresh)
    document.removeEventListener('visibilitychange', refresh)
    ws.offReconnected(refresh)
  }
}

export function otherOnlineDevices(devices, currentDeviceId) {
  return devices.filter(
    (device) => device.device_id && device.device_id !== currentDeviceId && device.is_ws_connected,
  )
}

export function getDeviceIcon(device) {
  if (device?.protocol === 'chromecast') return 'mdi-cast'
  if (device?.protocol === 'dlna') return 'mdi-television-classic'
  if (device?.protocol === 'airplay') return 'mdi-apple-airplay'
  const platform = (device?.platform || '').toLowerCase()
  const browser = (device?.browser || '').toLowerCase()
  const userAgent = (device?.user_agent || '').toLowerCase()

  const kind = platform + ' ' + userAgent
  if (/smart.?tv|android tv|tvos|television/.test(kind) || platform.includes('tv')) {
    return 'mdi-television'
  }
  if (/ipad|tablet/.test(kind)) return 'mdi-tablet'
  if (/android|iphone|mobile/.test(kind) || platform === 'ios') return 'mdi-cellphone'
  if (platform.includes('mac') || platform.includes('darwin')) {
    return 'mdi-apple'
  }
  if (platform.includes('windows') || platform.includes('win')) {
    return 'mdi-microsoft-windows'
  }
  if (platform.includes('linux')) {
    return 'mdi-linux'
  }
  if (browser.includes('chrome')) return 'mdi-google-chrome'
  if (browser.includes('firefox')) return 'mdi-firefox'
  if (browser.includes('safari')) return 'mdi-apple-safari'
  if (browser.includes('edge')) return 'mdi-microsoft-edge'

  return 'mdi-devices'
}

export function targetKey(device) {
  if (!device) return null
  return device.protocol && device.protocol !== 'streamarr'
    ? 'cast:' + device.id
    : 'device:' + (device.device_id || device.guid)
}
