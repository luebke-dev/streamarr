import { isIosApp } from 'src/utils/desktopPlatform'
import { shallowRef } from 'vue'
import { setLocalStorageItem } from 'src/utils/storageQuota'

export const ACCESS_TOKEN_KEY = 'access_token'
export const REFRESH_TOKEN_KEY = 'refresh_token'
export const SERVER_URL_KEY = 'streamarr-server-url'

// Token storage model — differs by platform so the web build is not exposed to
// the localStorage XSS-exfiltration vector:
//
//  • Web: the refresh token lives ONLY in a backend-set httpOnly/Secure cookie
//    that JavaScript cannot read; the short-lived access token is held in a
//    module-local variable (memory), never persisted. A page reload drops the
//    in-memory access token and the app silently mints a new one from the
//    cookie at startup (see auth store initialize()).
//  • iOS uses the device Keychain. Android keeps the current Capacitor
//    localStorage path. A browser tab on either device is still the web build.
//  • The Tauri shell manages its own keyring through shellTransport.
//
// The X-Client-Platform header in boot/axios.js selects cookie or body.

export function isNativePlatform() {
  return Boolean(
    typeof window !== 'undefined' && window.Capacitor?.isNativePlatform?.(),
  )
}

// In-memory access token for the web build (not persisted).
let memoryAccessToken = null
let appleSession = null
let revision = 0

// Never fall back to Web Storage if a native build is missing its Keychain bridge.
function iosStore() {
  const bridge = window.Capacitor?.Plugins?.StreamarrSession
  if (!bridge) throw new Error('Streamarr Keychain unavailable')
  return bridge
}

function currentAppleSession() {
  return appleSession?.server === getConfiguredServerUrl() ? appleSession : null
}

export async function restoreNativeSession() {
  if (!isIosApp()) return
  const server = getConfiguredServerUrl()
  if (!server || !server.startsWith('https://')) return
  const pending = ++revision
  const stored = await iosStore().read({ server })
  if (revision !== pending || getConfiguredServerUrl() !== server) return
  appleSession = stored?.server === server && stored.access && stored.refresh ? stored : null
}

export function getAccessToken() {
  if (isIosApp()) return currentAppleSession()?.access || null
  if (isNativePlatform()) {
    return localStorage.getItem(ACCESS_TOKEN_KEY)
  }
  return memoryAccessToken
}

export function getRefreshToken() {
  if (isIosApp()) return currentAppleSession()?.refresh || null
  // Web: the refresh token is an httpOnly cookie, not reachable from JS.
  if (isNativePlatform()) {
    return localStorage.getItem(REFRESH_TOKEN_KEY)
  }
  return null
}

export function saveAuthTokens(accessToken, refreshToken) {
  if (isIosApp()) {
    const next = { server: getConfiguredServerUrl(), access: accessToken, refresh: refreshToken }
    const pending = ++revision
    return iosStore().save(next).then(() => {
      if (revision !== pending || next.server !== getConfiguredServerUrl()) {
        throw new Error('Session superseded')
      }
      appleSession = next
    })
  }
  if (isNativePlatform()) {
    try {
      setLocalStorageItem(ACCESS_TOKEN_KEY, accessToken)
      setLocalStorageItem(REFRESH_TOKEN_KEY, refreshToken)
    } catch (error) {
      clearAuthTokens()
      throw error
    }
    return
  }
  // Web: keep only the access token, in memory. The refresh token (if any) is
  // ignored here because it is delivered as an httpOnly cookie by the backend.
  memoryAccessToken = accessToken || null
}

export function clearAuthTokens() {
  memoryAccessToken = null
  localStorage.removeItem(ACCESS_TOKEN_KEY)
  localStorage.removeItem(REFRESH_TOKEN_KEY)
  if (isIosApp()) {
    revision++
    appleSession = null
    return iosStore().clear()
  }
}

// The configured server identifies the library even while Android uses Link.
export const linkRoute = shallowRef(null)

export function getServerUrl(fallback = '') {
  const local = getConfiguredServerUrl(fallback)
  return linkRoute.value?.local === local ? linkRoute.value.remote : local
}

export function getConfiguredServerUrl(fallback = '') {
  return localStorage.getItem(SERVER_URL_KEY) || fallback
}

// The bundled UI origin does not host an API. Wait for login or QR setup.
export function needsServerAddress() {
  return isNativePlatform() && !getConfiguredServerUrl()
}

export function setServerUrl(url) {
  if (url !== getConfiguredServerUrl()) linkRoute.value = null
  setLocalStorageItem(SERVER_URL_KEY, url)
}

// Shared backend-URL builder used by both the auth store (OIDC login) and the
// OIDC callback page. Resolves the configured server URL (falling back to the
// current origin) and returns the URL object plus a serializer that emits an
// absolute href when an explicit server is configured (native builds) or a
// relative path for same-origin web deployments. Mutate the returned `url`
// (e.g. url.searchParams.set(...)) before calling toHref().
export function buildServerUrl(path) {
  const baseUrl = getServerUrl().replace(/\/+$/, '')
  const useAbsolute = Boolean(baseUrl)
  const url = new URL(`${baseUrl || window.location.origin}${path}`)
  return {
    url,
    toHref: () => (useAbsolute ? url.toString() : `${url.pathname}${url.search}`),
  }
}
