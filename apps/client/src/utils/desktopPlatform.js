import { isTauri as isTauriRuntime } from '@tauri-apps/api/core'

const EXTERNAL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:', 'tel:'])

let desktopRuntime

export function isDesktopApp() {
  if (desktopRuntime === undefined) {
    desktopRuntime = isTauriRuntime()
  }
  return desktopRuntime
}

/**
 * Whether this is the Android shell (Capacitor, not a browser tab).
 *
 * Asks Capacitor rather than sniffing the user agent: the web build runs in Chrome on
 * Android too, and it must keep the web player. `getPlatform()` is only meaningful when
 * `isNativePlatform()` is true, so both are checked.
 */
function isCapacitorApp(platform) {
  if (typeof window === 'undefined') return false
  const capacitor = window.Capacitor
  if (!capacitor?.isNativePlatform?.()) return false
  return capacitor.getPlatform?.() === platform
}

export function isAndroidApp() {
  return isCapacitorApp('android')
}

export function isIosApp() {
  return isCapacitorApp('ios')
}

export function reloadDesktopWindow() {
  window.location.reload()
}

export async function openExternalUrl(value) {
  let url
  try {
    url = new URL(value, window.location.href)
  } catch {
    return false
  }

  if (
    !EXTERNAL_PROTOCOLS.has(url.protocol) ||
    (url.protocol === 'http:' && (isDesktopApp() || isAndroidApp() || isIosApp()))
  ) {
    return false
  }

  if (isDesktopApp()) {
    const { openUrl } = await import('@tauri-apps/plugin-opener')
    await openUrl(url.href)
  } else {
    window.open(url.href, '_blank', 'noopener,noreferrer')
  }

  return true
}
