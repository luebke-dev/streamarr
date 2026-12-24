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

export function desktopNavigation() {
  return {
    state: () => invoke('couch_state'),
    pads: () => invoke('couch_pads').catch(() => []),
    setActive: (active) => invoke('set_couch_mode', { active }),
    fullscreen: (fullscreen) => invoke('couch_set_fullscreen', { fullscreen }).catch(() => null),
  }
}
