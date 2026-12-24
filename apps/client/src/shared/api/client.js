import axios from 'axios'
import { getServerUrl, isNativePlatform } from 'src/platform/authStorage'
import { isDesktopApp } from 'src/platform/runtime'
import { installShellTransport } from 'src/platform/desktop/shellTransport'

// The shell intercepts fetch, not XMLHttpRequest. Install the transport before
// creating the single client used by all services, including authentication.
installShellTransport()

export const isNative = isNativePlatform()
export const usesShellTransport = isDesktopApp()

export const api = axios.create({
  baseURL: getServerUrl(),
  timeout: 10000,
  // Send the httpOnly refresh cookie (web build) on /api/auth/* requests.
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
    // Tell the backend which token-delivery model to use: web ⇒ httpOnly
    // refresh cookie, native ⇒ refresh token in the response body.
    'X-Client-Platform': isNative ? 'native' : 'web',
  },
  ...(isNative || usesShellTransport ? { adapter: 'fetch' } : {}),
  // CapacitorHttp reads init.body or Request.body. On older WebViews the
  // latter is missing, so let Axios pass the URL and init to fetch directly.
  ...(isNative && !('body' in (globalThis.Request?.prototype ?? {}))
    ? { env: { Request: null } }
    : {}),
})
