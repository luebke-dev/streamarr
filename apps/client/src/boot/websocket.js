/**
 * Global WebSocket boot file.
 *
 * Initializes a persistent WebSocket connection that stays active
 * across the entire application. Automatically connects when the user
 * logs in and disconnects on logout.
 */

import { defineBoot } from '#q-app/wrappers'
import { watch } from 'vue'
import { useAuthStore } from 'src/shared/session/auth'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { getServerUrl } from 'src/platform/authStorage'
import { logger } from 'src/shared/utils/logger'

export default defineBoot(({ app, router }) => {
  const authStore = useAuthStore()
  const { connect, disconnect, isConnected, onGlobalEvent } = useWebSocket()

  async function revoked(data) {
    if (!data?.device_id || data.device_id !== authStore.deviceId) return
    await authStore.clearAuthState()
    await router.replace('/auth/login')
  }

  async function recoverSession(code) {
    if (!authStore.isAuthenticated) return
    if (code === 4003) {
      await authStore.clearAuthState()
      return router.replace('/auth/login')
    }
    if (code === 4001) {
      try {
        return await authStore.refreshAccessToken()
      } catch (error) {
        if (!authStore.isAuthenticated) await router.replace('/auth/login')
        throw error
      }
    }
    const { getCurrentUser } = await import('src/shared/session/userApi')
    if (authStore.isAuthenticated) await getCurrentUser({ timeout: 5000 })
  }

  // Login often changes both values in the same tick. Open one connection
  // and preserve the active subscriptions across a token refresh.
  watch(
    [() => authStore.isAuthenticated, () => authStore.accessToken, () => getServerUrl()],
    ([authenticated], [wasAuthenticated]) => {
      if (!authenticated) {
        disconnect()
        return
      }
      if (wasAuthenticated) disconnect({ clearHandlers: false })
      onGlobalEvent('device_revoked', revoked)
      connect({ recoverSession })
    },
    { immediate: true },
  )

  // Make WebSocket available globally via app.config for debugging
  app.config.globalProperties.$websocket = {
    connect,
    disconnect,
    get isConnected() {
      return isConnected.value
    },
  }

  logger.debug('[WebSocket Boot] WebSocket boot initialized')
})
