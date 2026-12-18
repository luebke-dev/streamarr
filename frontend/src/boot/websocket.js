/**
 * Global WebSocket boot file.
 *
 * Initializes a persistent WebSocket connection that stays active
 * across the entire application. Automatically connects when the user
 * logs in and disconnects on logout.
 */

import { defineBoot } from '#q-app/wrappers'
import { watch } from 'vue'
import { useAuthStore } from 'src/stores/auth'
import { useWebSocket } from 'src/composables/useWebSocket'
import { getServerUrl } from 'src/utils/authStorage'
import { logger } from 'src/utils/logger'

export default defineBoot(({ app, router }) => {
  const authStore = useAuthStore()
  const { connect, disconnect, isConnected, onGlobalEvent } = useWebSocket()

  async function revoked(data) {
    if (!data?.device_id || data.device_id !== authStore.deviceId) return
    await authStore.clearAuthState()
    await router.replace('/auth/login')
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
      connect()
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
