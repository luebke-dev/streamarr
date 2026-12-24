import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { api } from 'src/shared/api/client'
import { forgetShellTokens } from 'src/platform/desktop/session'
import {
  buildServerUrl,
  clearAuthTokens,
  getAccessToken,
  getRefreshToken,
  isNativePlatform,
  needsServerAddress,
  restoreNativeSession,
  saveAuthTokens,
} from 'src/platform/authStorage'
import { getDeviceInfo, getOrCreateDeviceId } from 'src/shared/session/deviceIdentity'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import { logger } from 'src/shared/utils/logger'
import { sanitizeRedirect } from 'src/shared/navigation/redirect'
import { synchronizeDesktopConnection } from 'src/platform/desktop/desktopConnection'

export const useAuthStore = defineStore('auth', () => {
  // State
  const user = ref(null)
  const accessToken = ref(null)
  const refreshToken = ref(null)
  const deviceId = ref(getOrCreateDeviceId())
  const isAuthenticated = ref(false)
  const isLoading = ref(false)
  const gamingEnabled = ref(true)
  const oidcEnabled = ref(false)
  const localAuthEnabled = ref(true)
  const qrLoginEnabled = ref(false)
  const initialized = ref(false)
  let refreshController
  const refreshPromise = ref(null) // Prevent concurrent refresh requests
  const initPromise = ref(null) // Prevent concurrent initialization
  const logoutPromise = ref(null) // Prevent concurrent logout requests

  // Getters
  const isLoggedIn = computed(() => isAuthenticated.value && !!user.value)
  const isSuperuser = computed(() => user.value?.is_superuser || false)
  const isAdmin = computed(() => user.value?.is_superuser || false)
  const userDisplayName = computed(() => {
    if (!user.value) return ''
    return (
      `${user.value.first_name} ${user.value.last_name}`.trim() ||
      user.value.preferred_username ||
      user.value.email
    )
  })

  // Language settings getters
  const uiLanguage = computed(() => user.value?.ui_language || 'en-US')
  const audioLanguages = computed(() => user.value?.audio_languages || ['en'])
  const subtitleLanguage = computed(() => user.value?.subtitle_language || null)

  // Actions
  function loadTokensFromStorage() {
    // Native persists both tokens; web keeps nothing across reloads (the access
    // token lives in memory and is re-minted from the httpOnly cookie on init).
    const storedAccessToken = getAccessToken()
    const storedRefreshToken = getRefreshToken()

    if (isNativePlatform()) {
      if (storedAccessToken && storedRefreshToken) {
        accessToken.value = storedAccessToken
        refreshToken.value = storedRefreshToken
      }
    } else if (storedAccessToken) {
      accessToken.value = storedAccessToken
    }
  }

  async function saveTokensToStorage(newAccessToken, newRefreshToken) {
    cancelRefresh()
    const stored = saveAuthTokens(newAccessToken, newRefreshToken)
    if (stored) await stored
    accessToken.value = newAccessToken
    refreshToken.value = newRefreshToken
  }

  function cancelRefresh() {
    refreshController?.abort()
    refreshController = null
    refreshPromise.value = null
  }

  function clearTokensFromStorage() {
    cancelRefresh()
    accessToken.value = null
    refreshToken.value = null
    return clearAuthTokens()
  }

  const serverUnavailable = ref(false)

  async function fetchAuthStatus() {
    try {
      isLoading.value = true
      const response = await api.get('/api/auth/status')

      serverUnavailable.value = false
      isAuthenticated.value = response.data.authenticated
      user.value = response.data.user
      gamingEnabled.value = response.data.gaming_enabled !== false
      oidcEnabled.value = response.data.oidc_enabled === true
      qrLoginEnabled.value = response.data.qr_login_enabled === true
      localAuthEnabled.value =
        response.data.local_auth_enabled ?? response.data.auth_methods?.includes('local') ?? true

      return response.data
    } catch (error) {
      serverUnavailable.value = !error.response || error.response.status >= 500
      logger.error('Failed to fetch auth status:', error)
      // Don't throw error to prevent blocking app initialization
      isAuthenticated.value = false
      user.value = null
      oidcEnabled.value = false
      qrLoginEnabled.value = false
      localAuthEnabled.value = true
      return { authenticated: false, user: null, oidc_enabled: false, local_auth_enabled: true }
    } finally {
      isLoading.value = false
    }
  }

  async function fetchUserInfo() {
    try {
      const response = await api.get('/api/auth/me')
      user.value = response.data
      isAuthenticated.value = true
      syncCodecSettings().catch((err) => logger.warn('Codec sync failed (non-fatal):', err))
      return response.data
    } catch (error) {
      logger.error('Failed to fetch user info:', error)
      // Only tear down the session on a definitive auth rejection. Transient
      // network blips or 5xx must NOT wipe freshly-established tokens — the
      // axios 401 interceptor already handles genuine auth failures.
      const status = error.response?.status
      if (status === 401 || status === 403) {
        logout()
      }
      throw error
    }
  }

  async function login(returnTo = null) {
    if (!oidcEnabled.value) {
      throw new Error('OIDC authentication is not enabled')
    }

    const { url: loginUrl, toHref } = buildServerUrl('/api/auth/login')
    loginUrl.searchParams.set('device_id', deviceId.value)
    const target = sanitizeRedirect(
      returnTo || `${window.location.pathname}${window.location.search}`,
    )
    if (target !== '/auth/login') {
      loginUrl.searchParams.set('return_to', target)
    }
    window.location.href = toHref()
  }

  function localLogin(email, password) {
    return deviceLogin('/api/auth/local/login', { email, password })
  }

  function qrLogin(grant, verifier) {
    return deviceLogin('/api/auth/qr/exchange', { grant, verifier })
  }

  async function deviceLogin(path, credentials) {
    try {
      isLoading.value = true
      const deviceInfo = getDeviceInfo()
      deviceId.value = deviceInfo.device_id
      const response = await api.post(path, {
        ...credentials,
        device_id: deviceInfo.device_id,
        device_info: deviceInfo,
      })

      const { access_token, refresh_token } = response.data
      await saveTokensToStorage(access_token, refresh_token)
      isAuthenticated.value = true

      // Benutzerinformationen laden
      await fetchUserInfo()

      return response.data
    } catch (error) {
      logger.error('Device login failed', error.response?.status)
      throw error
    } finally {
      isLoading.value = false
    }
  }

  function handleLoginCallback() {
    // Accept tokens ONLY from the URL fragment. The fragment is never sent to
    // the server, kept out of access logs, and not leaked via the Referer
    // header — unlike the query string, so we deliberately do not fall back to
    // window.location.search here.
    const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ''))
    const urlAccessToken = hashParams.get('access_token')
    // Web OIDC no longer carries the refresh token in the fragment — it arrives
    // as an httpOnly cookie. Native callback (if any) may still include it.
    const urlRefreshToken = hashParams.get('refresh_token')

    if (urlAccessToken) {
      window.history.replaceState({}, document.title, window.location.pathname)
      return saveTokensToStorage(urlAccessToken, urlRefreshToken).then(() => {
        isAuthenticated.value = true
        return fetchUserInfo()
      })
    } else {
      throw new Error('No tokens found in callback URL')
    }
  }

  async function refreshAccessToken() {
    // Native needs a JS refresh token; web refreshes from the httpOnly cookie
    // and therefore has no local token to check.
    if (isNativePlatform() && !refreshToken.value) {
      throw new Error('No refresh token available')
    }

    // Return existing promise if refresh is already in progress
    if (refreshPromise.value) {
      return refreshPromise.value
    }

    const controller = new AbortController()
    refreshController = controller
    refreshPromise.value = _performTokenRefresh(controller.signal)
    try {
      return await refreshPromise.value
    } finally {
      if (controller === refreshController) {
        refreshPromise.value = null
        refreshController = null
      }
    }
  }

  async function _performTokenRefresh(signal) {
    try {
      // Native sends its refresh token in the Authorization header; web sends
      // nothing and lets the httpOnly cookie (withCredentials) authenticate.
      const config = isNativePlatform()
        ? { headers: { Authorization: `Bearer ${refreshToken.value}` } }
        : {}
      const response = await api.post('/api/auth/refresh', {}, { ...config, signal })
      signal.throwIfAborted()
      refreshController = null

      const { access_token, refresh_token } = response.data
      await saveTokensToStorage(access_token, refresh_token)

      return response.data
    } catch (error) {
      if (signal.aborted) throw error
      // A 401 here just means "no valid session" — the expected outcome for an
      // anonymous visitor or an expired cookie, and the normal end of the
      // silent refresh we attempt on every web load. Log it quietly; only a
      // genuine failure (network/5xx) is worth an error.
      if (error.response?.status === 401) {
        logger.debug('No refreshable session (refresh cookie absent or expired)')
      } else {
        logger.error('Failed to refresh token:', error)
      }
      if ([401, 403].includes(error.response?.status)) await clearAuthState()
      throw error
    }
  }

  async function clearAuthState() {
    try {
      await clearTokensFromStorage()
    } catch {
      logger.warn('Native session could not be removed from the device')
    }
    // The shell keeps its own copy of the credentials in the OS keyring, so clearing
    // only the browser storage would leave the session restorable on the next start —
    // the user would appear logged out and then be logged back in.
    // Fire-and-forget: a sign-out must complete even if the keyring is unavailable.
    forgetShellTokens().catch((error) => {
      logger.warn('Shell-Token konnten nicht entfernt werden:', error)
    })
    user.value = null
    isAuthenticated.value = false
    // Purge cached personal API responses (watch history, library listings,
    // profile data) from both the in-memory Map and IndexedDB so a logged-
    // out user's data doesn't linger on shared/kiosk devices. Predicate `true`
    // matches every cache entry.
    try {
      await invalidateApiCache()
    } catch (error) {
      logger.warn('Failed to clear API cache on logout:', error)
    }
  }

  async function logout() {
    // Return existing promise if logout is already in progress
    if (logoutPromise.value) {
      return logoutPromise.value
    }

    logoutPromise.value = _performLogout()

    try {
      return await logoutPromise.value
    } finally {
      logoutPromise.value = null
    }
  }

  async function _performLogout() {
    try {
      if (isAuthenticated.value) {
        const response = await api.post('/api/auth/logout')

        // Falls OIDC Logout URL zurückgegeben wird
        if (response.data.logout_url) {
          await clearAuthState()
          // Validate redirect URL — only allow same-origin or relative paths
          const logoutUrl = response.data.logout_url
          if (logoutUrl.startsWith('/') || logoutUrl.startsWith(window.location.origin)) {
            window.location.href = logoutUrl
          }
          return
        }
      }
    } catch (error) {
      logger.error('Logout error:', error)
    }

    // Lokaler Logout
    await clearAuthState()
  }

  async function initialize() {
    if (initialized.value) {
      return
    }

    // Return existing promise if initialization is already in progress
    if (initPromise.value) {
      return initPromise.value
    }

    initPromise.value = _performInitialization()

    try {
      const result = await initPromise.value
      return result
    } finally {
      initPromise.value = null
    }
  }

  async function _performInitialization() {
    try {
      const nativeConnection = await synchronizeDesktopConnection()
      if (nativeConnection) deviceId.value = nativeConnection.device_id
      if (needsServerAddress()) return
      // Token aus Storage laden (native) bzw. Memory (web)
      try {
        await restoreNativeSession()
      } catch {
        logger.warn('Native session could not be read from the device')
      }
      loadTokensFromStorage()

      // Web: the in-memory access token does not survive a reload, but an
      // httpOnly refresh cookie might — silently mint a fresh access token from
      // it before checking status, so a reload keeps the user signed in.
      if (!accessToken.value && !isNativePlatform()) {
        try {
          await refreshAccessToken()
        } catch {
          // No cookie / not signed in — proceed as anonymous.
        }
      }

      // Auth-Status prüfen
      await fetchAuthStatus()

      // Falls Token vorhanden aber nicht authentifiziert, versuche Refresh
      if (accessToken.value && !isAuthenticated.value && !serverUnavailable.value) {
        try {
          await refreshAccessToken()
          await fetchAuthStatus()
        } catch (refreshError) {
          logger.error('Token refresh failed during initialization:', refreshError)
          serverUnavailable.value = !refreshError.response || refreshError.response.status >= 500
        }
      }
    } catch (error) {
      logger.error('Auth initialization failed:', error)
    } finally {
      initialized.value = true
    }
  }

  function detectSupportedVideoCodecs() {
    const video = document.createElement('video')
    const codecs = []
    // H.264 / AVC
    if (video.canPlayType('video/mp4; codecs="avc1.42E01E"')) codecs.push('h264')
    // H.265 / HEVC
    if (
      video.canPlayType('video/mp4; codecs="hev1.1.6.L93.90"') ||
      video.canPlayType('video/mp4; codecs="hvc1.1.6.L93.90"')
    )
      codecs.push('hevc')
    // AV1
    if (
      video.canPlayType('video/mp4; codecs="av01.0.04M.08"') ||
      video.canPlayType('video/webm; codecs="av01"')
    )
      codecs.push('av1')
    // VP9
    if (video.canPlayType('video/webm; codecs="vp9"')) codecs.push('vp9')
    // VP8
    if (video.canPlayType('video/webm; codecs="vp8"')) codecs.push('vp8')
    return codecs
  }

  function detectSupportedAudioCodecs() {
    const video = document.createElement('video')
    const codecs = []
    // AAC
    if (video.canPlayType('audio/mp4; codecs="mp4a.40.2"')) codecs.push('aac')
    // MP3
    if (video.canPlayType('audio/mpeg')) codecs.push('mp3')
    // Opus
    if (
      video.canPlayType('audio/ogg; codecs="opus"') ||
      video.canPlayType('audio/webm; codecs="opus"')
    )
      codecs.push('opus')
    // Vorbis
    if (video.canPlayType('audio/ogg; codecs="vorbis"')) codecs.push('vorbis')
    // AC-3 (Dolby Digital)
    if (video.canPlayType('audio/ac3') || video.canPlayType('audio/mp4; codecs="ac-3"'))
      codecs.push('ac3')
    // E-AC-3 (Dolby Digital Plus)
    if (video.canPlayType('audio/eac3') || video.canPlayType('audio/mp4; codecs="ec-3"'))
      codecs.push('eac3')
    // FLAC
    if (video.canPlayType('audio/flac')) codecs.push('flac')
    return codecs
  }

  async function syncCodecSettings() {
    try {
      const supportedVideoCodecs = detectSupportedVideoCodecs()
      const supportedAudioCodecs = detectSupportedAudioCodecs()

      // Fetch current settings to preserve existing bonus/penalty values
      const currentRes = await api.get('/api/users/me/codec-settings')
      const current = currentRes.data

      await api.put('/api/users/me/codec-settings', {
        supported_video_codecs: supportedVideoCodecs,
        supported_audio_codecs: supportedAudioCodecs,
        // Keep existing bonus/penalty or fall back to sensible defaults
        codec_match_bonus: current.codec_match_bonus || 5,
        codec_mismatch_penalty: current.codec_mismatch_penalty || 10,
      })
    } catch (error) {
      // Non-critical — don't block login on failure
      logger.warn('Failed to sync codec settings:', error)
    }
  }

  async function updateLanguageSettings(settings) {
    try {
      const response = await api.put('/api/users/me/language-settings', settings)
      // Update user object with new language settings
      if (user.value) {
        user.value = {
          ...user.value,
          ui_language: response.data.ui_language,
          audio_languages: response.data.audio_languages,
          subtitle_language: response.data.subtitle_language,
        }
      }
      return response.data
    } catch (error) {
      logger.error('Failed to update language settings:', error)
      throw error
    }
  }

  async function fetchLanguageSettings() {
    try {
      const response = await api.get('/api/users/me/language-settings')
      return response.data
    } catch (error) {
      logger.error('Failed to fetch language settings:', error)
      throw error
    }
  }

  async function fetchPlaybackPreferences() {
    try {
      const response = await api.get('/api/users/me/playback-preferences')
      return response.data
    } catch (error) {
      logger.error('Failed to fetch playback preferences:', error)
      throw error
    }
  }

  async function updatePlaybackPreferences(prefs) {
    try {
      const response = await api.put('/api/users/me/playback-preferences', prefs)
      return response.data
    } catch (error) {
      logger.error('Failed to update playback preferences:', error)
      throw error
    }
  }

  async function fetchGamingPreferences() {
    try {
      const response = await api.get('/api/users/me/gaming-preferences')
      return response.data
    } catch (error) {
      logger.error('Failed to fetch gaming preferences:', error)
      throw error
    }
  }

  async function updateGamingPreferences(prefs) {
    try {
      const response = await api.put('/api/users/me/gaming-preferences', prefs)
      return response.data
    } catch (error) {
      logger.error('Failed to update gaming preferences:', error)
      throw error
    }
  }

  return {
    // State
    user,
    accessToken,
    refreshToken,
    deviceId,
    isAuthenticated,
    isLoading,
    gamingEnabled,
    oidcEnabled,
    localAuthEnabled,
    qrLoginEnabled,
    initialized,
    serverUnavailable,
    refreshPromise,
    initPromise,

    // Getters
    isLoggedIn,
    isSuperuser,
    isAdmin,
    userDisplayName,
    uiLanguage,
    audioLanguages,
    subtitleLanguage,

    // Actions
    loadTokensFromStorage,
    saveTokensToStorage,
    clearTokensFromStorage,
    fetchAuthStatus,
    fetchUserInfo,
    login,
    localLogin,
    qrLogin,
    clearAuthState,
    handleLoginCallback,
    refreshAccessToken,
    logout,
    initialize,
    updateLanguageSettings,
    fetchLanguageSettings,
    fetchPlaybackPreferences,
    updatePlaybackPreferences,
    fetchGamingPreferences,
    updateGamingPreferences,
    syncCodecSettings,
    detectSupportedVideoCodecs,
    detectSupportedAudioCodecs,
    getDeviceInfo,
  }
})
