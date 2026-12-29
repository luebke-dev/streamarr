import { defineBoot } from '#q-app/wrappers'
import axios from 'axios'
import { api, isNative, usesShellTransport } from 'src/shared/api/client'
import { handTokensToShell } from 'src/platform/desktop/session'
import { startLinkRouting } from 'src/shared/api/linkRouting'
import { useAuthStore } from 'src/shared/session/auth'
import { getAccessToken, getServerUrl } from 'src/platform/authStorage'
import { logger } from 'src/shared/utils/logger'

export default defineBoot(async ({ app, router }) => {
  let retryRoute
  const authStore = useAuthStore()

  // Request interceptor - add auth token to every request
  api.interceptors.request.use(
    (config) => {
      // Always re-read baseURL from localStorage so changes (e.g. after login or
      // settings update) take effect immediately without a full page reload.
      config.baseURL = getServerUrl()
      if (isNative || usesShellTransport) {
        const server = new URL(config.baseURL)
        const target = new URL(config.url, server)
        if (
          target.protocol !== 'https:' ||
          target.origin !== server.origin ||
          target.username ||
          target.password
        ) {
          throw new Error('Request outside selected HTTPS server')
        }
      }
      if (retryRoute) config._routeOwner = authStore.user?.guid
      // Read the current token after checking the destination.
      // Don't overwrite if a custom Authorization header is already set (e.g. play tokens for stream API)
      const token = getAccessToken()
      if (token && !config.headers.Authorization && !config.url?.includes('/auth/qr/exchange')) {
        config.headers.Authorization = `Bearer ${token}`
      }
      return config
    },
    (error) => {
      return Promise.reject(error)
    },
  )

  // Response interceptor with improved error handling
  api.interceptors.response.use(
    (response) => {
      // A login or refresh response carries fresh tokens; the shell stores them.
      handTokensToShell(response?.data)
      return response
    },
    async (error) => {
      const originalRequest = error.config
      if (
        retryRoute &&
        !error.response &&
        !axios.isCancel(error) &&
        ['get', 'head'].includes(originalRequest?.method) &&
        originalRequest.url?.startsWith('/api/') &&
        !originalRequest._routeRetry &&
        (await retryRoute(originalRequest.baseURL)) &&
        authStore.user?.guid === originalRequest._routeOwner
      ) {
        originalRequest._routeRetry = true
        return api.request(originalRequest)
      }

      // Skip retry logic for auth endpoints to avoid infinite loops
      const isAuthEndpoint =
        originalRequest?.url?.includes('/auth/refresh') ||
        originalRequest?.url?.includes('/auth/status') ||
        originalRequest?.url?.includes('/auth/login') ||
        originalRequest?.url?.includes('/auth/local/login') ||
        originalRequest?.url?.includes('/auth/qr/exchange') ||
        originalRequest?.url?.includes('/auth/logout')

      // Skip auth retry if explicitly requested or for stream endpoints
      // Stream endpoints use play tokens (not JWTs), so JWT refresh would be pointless
      const isStreamEndpoint = originalRequest?.url?.includes('/api/stream/')
      const skipAuthRetry = originalRequest?._skipAuthRetry || isStreamEndpoint

      // Handle 401 errors (unauthorized) with safety checks
      // Don't retry auth endpoints to prevent infinite loops
      if (
        error.response?.status === 401 &&
        originalRequest &&
        !originalRequest._retry &&
        !isAuthEndpoint &&
        !skipAuthRetry
      ) {
        originalRequest._retry = true

        try {
          // Attempt a refresh when we might have a live session. Native holds a
          // JS refresh token, so we can check for it. Web keeps only an
          // in-memory access token and an httpOnly refresh cookie that JS cannot
          // read — so we must always *try*: on a cold load the access token has
          // not been minted from the cookie yet, and gating on it would let those
          // first requests fail instead of being retried. The cookie decides; if
          // there is none the refresh 401s and we fall through to logout below.
          // Concurrent 401s share one refresh via the store's refreshPromise.
          const canRefresh = isNative ? Boolean(authStore?.refreshToken) : true
          if (authStore && canRefresh) {
            await authStore.refreshAccessToken()

            // Retry the original request with new token
            const token = authStore.accessToken
            if (token && originalRequest.headers) {
              originalRequest.headers.Authorization = `Bearer ${token}`
              return api(originalRequest)
            }
          }
        } catch (refreshError) {
          logger.error('Token refresh failed:', refreshError)
          if (![401, 403].includes(refreshError.response?.status))
            return Promise.reject(refreshError)
          if (authStore) {
            authStore.logout()
          }
          router.push('/auth/login')
          return Promise.reject(refreshError)
        }
      }

      // Handle 401 errors - redirect to login if not authenticated
      // But don't redirect for auth endpoints or stream endpoints (they use play tokens)
      if (error.response?.status === 401 && !isAuthEndpoint && !isStreamEndpoint) {
        // Log status/URL only — never the raw response body, which can carry
        // sensitive auth/billing detail and is written to the production console.
        logger.error('Authentication error:', error.response.status, originalRequest?.url)

        // Check if user is not authenticated and redirect to login
        if (authStore && !authStore.isAuthenticated) {
          router.push('/auth/login')
        }
      } else if (error.response?.status >= 500) {
        logger.error('Server error:', error.response.status, originalRequest?.url)
      }

      return Promise.reject(error)
    },
  )

  app.config.globalProperties.$axios = api
  app.config.globalProperties.$api = api
  if (isNative) retryRoute = await startLinkRouting(api, authStore)
})
