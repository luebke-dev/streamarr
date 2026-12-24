import { computed, ref, toValue, watch } from 'vue'
import { api } from 'src/shared/api/client'
import { getServerUrl, linkRoute } from 'src/platform/authStorage'
import { getLinkRoute, isUsingLink, refreshServerRoute } from 'src/shared/api/linkRouting'

// Each API operation is authorized separately by the server. Keep the drawer
// and the dashboard out of view until this particular tunnel allows access.
export function useLinkAdministration(eligible = true) {
  const origin = computed(() =>
    toValue(eligible) && isUsingLink()
      ? (getServerUrl() || location.origin).replace(/\/+$/, '')
      : '',
  )
  const viaLink = computed(() => !!origin.value)
  const canRetryDirect = computed(() => viaLink.value && linkRoute.value?.remote === origin.value)
  const status = ref('direct')
  const attempts = ref(0)
  const retry = () => {
    attempts.value += 1
  }
  const canAdminister = computed(
    () => toValue(eligible) && (!viaLink.value || status.value === 'allowed'),
  )

  watch(
    [origin, attempts],
    async ([host], _, onCleanup) => {
      if (!host) {
        status.value = 'direct'
        return
      }
      let active = true
      let interceptor
      let verifying = false
      const verify = async () => {
        if (verifying) return
        verifying = true
        try {
          const { data } = await getLinkRoute(api)
          if (!active || host !== origin.value) return
          status.value =
            data?.url === host && data.administration_enabled === true ? 'allowed' : 'blocked'
        } catch {
          if (active) status.value = 'unavailable'
        } finally {
          verifying = false
        }
      }
      onCleanup(() => {
        active = false
        if (interceptor != null) api.interceptors.response.eject(interceptor)
      })
      status.value = 'checking'
      try {
        if (canRetryDirect.value) await refreshServerRoute()
        if (!active || host !== origin.value) return
        await verify()
        if (!active || status.value !== 'allowed') return
        // A local administrator may revoke access while this page is open.
        interceptor = api.interceptors.response.use(undefined, (error) => {
          if (
            active &&
            status.value === 'allowed' &&
            error.response?.status === 403 &&
            error.config?.url?.startsWith('/api/')
          ) {
            void verify()
          }
          return Promise.reject(error)
        })
      } catch {
        if (active) status.value = 'unavailable'
      }
    },
    { immediate: true },
  )
  return { canAdminister, canRetryDirect, viaLink, status, retry }
}
