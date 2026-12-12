import { ref, toValue, watch } from 'vue'
import { api } from 'boot/axios'
import { getAccessToken, getServerUrl } from 'src/utils/authStorage'
import { getArtworkImageUrl } from './useMediaFormatters'

// Only coalesce concurrent reads. The browser/WebView HTTP cache owns expiry,
// revalidation and eviction. Never persist credentials or temporary blob URLs.
const pending = new Map()

function acquire(path) {
  const server = getServerUrl()
  const token = getAccessToken()
  let entry = pending.get(path)
  if (!entry || entry.server !== server || entry.token !== token) {
    const controller = new AbortController()
    entry = { server, token, controller, readers: 0 }
    pending.set(path, entry)
    entry.result = api
      .get(path, { responseType: 'blob', signal: controller.signal })
      .then(({ data }) => (data?.type?.startsWith('image/') ? data : null))
      .catch(() => null)
      .finally(() => {
        if (pending.get(path) === entry) pending.delete(path)
      })
  }
  entry.readers++
  return entry
}

export function usePosterSource(source, onError) {
  const src = ref(null)
  watch(
    () => toValue(source),
    async (sourceUrl, _, onCleanup) => {
      const base = getServerUrl().replace(/\/+$/, '')
      // Native API responses may contain a fully qualified URL for this same server.
      const source =
        base && sourceUrl?.startsWith(base + '/api/') ? sourceUrl.slice(base.length) : sourceUrl
      const path = getArtworkImageUrl(source, { provider: 'resolved' })
      // Public proxy URLs can load directly, including lazy <img> requests.
      // Only local API paths may ever enter the authenticated axios client.
      if (!path?.startsWith('/api/') || path.startsWith('/api/media/images/proxy?')) {
        src.value = path
        return
      }
      src.value = null
      const entry = acquire(path)
      let active = true
      let url
      onCleanup(() => {
        active = false
        if (--entry.readers === 0) {
          if (pending.get(path) === entry) pending.delete(path)
          entry.controller.abort()
        }
        if (url) URL.revokeObjectURL(url)
      })
      const data = await entry.result
      if (!active) return
      if (!data) return onError?.()
      url = URL.createObjectURL(data)
      src.value = url
    },
    { immediate: true },
  )
  return src
}
