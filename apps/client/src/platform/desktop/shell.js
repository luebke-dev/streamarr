import { invoke } from '@tauri-apps/api/core'
// Window management and TV navigation are optional on the web.
export async function revealDesktop() {
  const { getCurrentWindow } = await import('@tauri-apps/api/window')
  const window = getCurrentWindow()
  await window.show()
  await window.setFocus()
}

export async function minimizeDesktop() {
  const { getCurrentWindow } = await import('@tauri-apps/api/window')
  await getCurrentWindow().minimize()
}

export function desktopPads() {
  return invoke('couch_pads').catch(() => [])
}
