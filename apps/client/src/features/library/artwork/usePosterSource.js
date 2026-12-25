import { ref, toValue, watch } from 'vue'
import { api } from 'src/shared/api/client'
import { getAccessToken, getServerUrl } from 'src/platform/authStorage'
import { getArtworkImageUrl } from 'src/shared/composables/useMediaFormatters'

// Only coalesce concurrent reads. The browser/WebView HTTP cache owns expiry,
// revalidation and eviction. Never persist credentials or temporary blob URLs.
const pending = new Map()

// WebKit's desktop transport deliberately disables HTTP redirects. An overlay
// cache miss returns a 302 to the original artwork. Only follow that one hop
// to the proxy or an uploaded image belonging to the same media item.
async function fetchArtwork(path, signal) {
  const options = { responseType: 'blob', signal }
  const overlay = /^\/api\/overlays\/serve\/([a-f0-9-]+)(?:\?|$)/i.exec(path)
  if (overlay) options.validateStatus = (status) => status === 200 || status === 302
  let response = await api.get(path, options)
  if (overlay && response.status === 302) {
    const target = response.headers?.get?.('location') ?? response.headers?.location
    if (signal.aborted || typeof target !== 'string') return null
    const upload = /^\/api\/media\/([a-f0-9-]+)\/images\/\w+\/content\/[\w-]+\.\w+$/i.exec(target)
    if (!target.startsWith('/api/media/images/proxy?url=') && upload?.[1] !== overlay[1])
      return null
    response = await api.get(target, { responseType: 'blob', signal })
  }
  const { data } = response
  return data?.type?.startsWith('image/') ? data : null
}

function acquire(path) {
  const server = getServerUrl()
  const token = getAccessToken()
  let entry = pending.get(path)
  if (!entry || entry.server !== server || entry.token !== token) {
    const controller = new AbortController()
    entry = { server, token, controller, readers: 0 }
    pending.set(path, entry)
    entry.result = fetchArtwork(path, controller.signal)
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
      if (sourceUrl instanceof Blob) {
        const url = URL.createObjectURL(sourceUrl)
        src.value = url
        onCleanup(() => URL.revokeObjectURL(url))
        return
      }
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

// A MediaSession needs a bitmap. Reuse the poster fetch and send only a small
// JPEG over Capacitor, never a server credential or an authenticated URL.
export async function notificationArtwork(url) {
  if (!url) return null
  const base = getServerUrl().replace(/\/+$/, '')
  const path =
    base && typeof url === 'string' && url.startsWith(base + '/api/') ? url.slice(base.length) : url
  let entry
  let bitmap
  try {
    let blob
    if (path instanceof Blob) {
      blob = path
    } else if (path.startsWith('/api/')) {
      entry = acquire(path)
      blob = await entry.result
    } else if (path.startsWith('https://')) {
      const response = await fetch(path, { credentials: 'omit', referrerPolicy: 'no-referrer' })
      if (response.ok) blob = await response.blob()
    }
    if (!blob?.type?.startsWith('image/') || blob.size > 12 * 1024 * 1024) return null
    bitmap = await createImageBitmap(blob)
    const scale = Math.min(1, 640 / bitmap.width, 360 / bitmap.height)
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(bitmap.width * scale))
    canvas.height = Math.max(1, Math.round(bitmap.height * scale))
    canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height)
    return canvas.toDataURL('image/jpeg', 0.85).split(',')[1] || null
  } catch {
    return null
  } finally {
    bitmap?.close()
    if (entry) entry.readers--
  }
}
