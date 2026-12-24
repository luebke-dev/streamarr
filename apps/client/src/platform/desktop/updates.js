import { Channel, invoke } from '@tauri-apps/api/core'
export function checkDesktopUpdate(channel, server, onProgress) {
  const progress = new Channel()
  progress.onmessage = onProgress
  return invoke('check_for_update', { channel, server, progress })
}

export const installDesktopUpdate = ({ channel, version, server }) =>
  invoke('install_desktop_update', { channel, version, server })
