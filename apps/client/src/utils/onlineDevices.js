export function otherOnlineDevices(devices, currentDeviceId) {
  return devices.filter(
    (device) => device.device_id && device.device_id !== currentDeviceId && device.is_ws_connected,
  )
}
