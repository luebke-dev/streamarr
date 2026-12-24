import { isServerAddress } from 'src/shared/utils/serverAddress'
import { isDesktopApp, isIosApp } from 'src/platform/runtime'
import { shallowRef } from 'vue'
import { setLocalStorageItem } from 'src/shared/utils/storageQuota'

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
//  • Android and iOS bind the login to its HTTPS server in native secure storage.
//    A browser tab on either device is still the web build.
//  • The Tauri shell manages its own keyring through shellTransport.
//
// The X-Client-Platform header in shared/api/client.js selects cookie or body.

export function isNativePlatform() {
  return Boolean(typeof window !== 'undefined' && window.Capacitor?.isNativePlatform?.())
}

// In-memory access token for the web build (not persisted).
let memoryAccessToken = null
let nativeSession = null
let revision = 0

function nativeStore() {
  const plugins = window.Capacitor?.Plugins
  if (isIosApp()) {
    if (!plugins?.StreamarrSession) throw new Error('Streamarr Keychain unavailable')
    return plugins.StreamarrSession
  }
  const android = plugins?.StreamarrPlayer
  if (!android?.readSession || !android.saveSession || !android.clearSession)
    throw new Error('Streamarr Keystore unavailable')
  return {
    read: (args) => android.readSession(args),
    save: (args) => android.saveSession(args),
    clear: () => android.clearSession(),
  }
}

function currentNativeSession() {
  return nativeSession?.server === getConfiguredServerUrl() ? nativeSession : null
}

function clearLegacyTokens() {
  localStorage.removeItem(ACCESS_TOKEN_KEY)
  localStorage.removeItem(REFRESH_TOKEN_KEY)
}

export async function restoreNativeSession() {
  if (!isNativePlatform()) return
  const server = getConfiguredServerUrl()
  if (!server) return
  const pending = ++revision
  const store = nativeStore()
  // Upgrade a legacy Android login once, on its original HTTPS server only.
  const access = localStorage.getItem(ACCESS_TOKEN_KEY)
  const refresh = localStorage.getItem(REFRESH_TOKEN_KEY)
  clearLegacyTokens()
  const stored = await store.read({ server })
  if (revision !== pending || getConfiguredServerUrl() !== server) return
  nativeSession = stored?.server === server && stored.access && stored.refresh ? stored : null
  if (!nativeSession && !isIosApp() && access && refresh) {
    await saveAuthTokens(access, refresh)
  }
}

export function getAccessToken() {
  return isNativePlatform() ? currentNativeSession()?.access || null : memoryAccessToken
}

export function getRefreshToken() {
  return isNativePlatform() ? currentNativeSession()?.refresh || null : null
}

export function saveAuthTokens(accessToken, refreshToken) {
  if (isNativePlatform()) {
    const next = { server: getConfiguredServerUrl(), access: accessToken, refresh: refreshToken }
    if (!next.server) throw new Error('HTTPS required')
    const pending = ++revision
    clearLegacyTokens()
    return nativeStore()
      .save(next)
      .then(() => {
        if (revision !== pending || next.server !== getConfiguredServerUrl()) {
          throw new Error('Session superseded')
        }
        nativeSession = next
      })
  }
  memoryAccessToken = accessToken || null
}

export function clearAuthTokens() {
  memoryAccessToken = null
  clearLegacyTokens()
  if (isNativePlatform()) {
    revision++
    nativeSession = null
    return nativeStore().clear()
  }
}

// The configured server identifies the library even while Android uses Link.
export const linkRoute = shallowRef(null)

export function getServerUrl(fallback = '') {
  const local = getConfiguredServerUrl(fallback)
  const remote = linkRoute.value?.local === local && linkRoute.value.remote
  return isServerAddress(remote) ? remote : local
}

export function getConfiguredServerUrl(fallback = '') {
  const stored = localStorage.getItem(SERVER_URL_KEY)
  if (isNativePlatform() || isDesktopApp()) {
    if (stored && !isServerAddress(stored)) {
      clearLegacyTokens()
      localStorage.removeItem(SERVER_URL_KEY)
      return ''
    }
    return stored || (isServerAddress(fallback) ? fallback : '')
  }
  return stored || fallback
}

// The bundled UI origin does not host an API. Wait for login or QR setup.
export function needsServerAddress() {
  return isNativePlatform() && !getConfiguredServerUrl()
}

export function setServerUrl(url) {
  if (url && !isServerAddress(url, { requireHttps: isNativePlatform() || isDesktopApp() })) {
    throw new Error('Invalid server address. HTTPS required.')
  }
  if (url !== getConfiguredServerUrl()) {
    linkRoute.value = null
    if (isNativePlatform()) clearLegacyTokens()
  }
  if (url) setLocalStorageItem(SERVER_URL_KEY, url)
  else localStorage.removeItem(SERVER_URL_KEY)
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
