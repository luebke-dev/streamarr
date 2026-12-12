import { ref, watch } from 'vue'
import { api } from 'boot/axios'
import { getServerUrl } from 'src/utils/authStorage'

// The native WebView serves its own origin. Use the authenticated client for
// server artwork only, keeping provider URLs outside the auth interceptor.
export function usePosterSource(source) {
  const src = ref(null)
  watch(
    source,
    async (path, _, onCleanup) => {
      if (!path?.startsWith('/api/') || !getServerUrl()) {
        src.value = path
        return
      }
      src.value = null
      const controller = new AbortController()
      let url
      onCleanup(() => {
        controller.abort()
        if (url) URL.revokeObjectURL(url)
      })
      const response = await api
        .get(path, { responseType: 'blob', signal: controller.signal })
        .catch(() => null)
      if (controller.signal.aborted || !response?.data?.type?.startsWith('image/')) return
      url = URL.createObjectURL(response.data)
      src.value = url
    },
    { immediate: true },
  )
  return src
}
