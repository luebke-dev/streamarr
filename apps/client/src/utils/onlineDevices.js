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
