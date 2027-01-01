import { onBeforeUnmount } from 'vue'
import { api } from 'src/shared/api/client'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'

const headers = { 'Cache-Control': 'no-cache', Pragma: 'no-cache' }

// Check the real delivery path, including the Coordinator, without reading a video
// segment into JS. Some proxies return a normal 200 even for a byte range.
async function probe(sessionId, token, signal) {
  const base = `/api/stream/${sessionId}`
  const options = {
    params: { token },
    headers,
    signal,
    timeout: 15000, // The API waits up to 12 seconds for FFmpeg's playlist.
    validateStatus: () => true,
    _skipAuthRetry: true,
  }
  const playlist = await api.get(`${base}/playlist.m3u8`, options)
  if (signal.aborted || ![200, 206].includes(playlist.status)) return playlist.status
  const segment = await api.get(`${base}/${sessionId}_000.ts`, {
    ...options,
    headers: { ...headers, Range: 'bytes=0-0' },
    responseType: 'arraybuffer',
  })
  return segment.status
}

export function useStreamReadiness({
  maxAttempts = 30,
  pollIntervalMs = 1000,
  timeoutMs = 30000,
} = {}) {
  const timers = useTimeoutRegistry()
  let active
  let disposed = false

  function cancelStreamReadiness() {
    active?.abort()
    timers.clearAll()
    active = null
  }

  onBeforeUnmount(() => {
    disposed = true
    cancelStreamReadiness()
  })

  async function poll(sessionId, token, signal) {
    for (let attempt = 1; attempt <= maxAttempts; attempt++) {
      let status
      try {
        status = await probe(sessionId, token, signal)
      } catch (error) {
        status = error?.response?.status
      }
      if (signal.aborted) return false
      if (status === 200 || status === 206) return true
      // A playlist or its first bytes can be temporarily unavailable. A rejected
      // play token cannot be repaired by polling with the same credentials.
      if (status >= 400 && status < 500 && ![404, 408, 416, 429].includes(status)) {
        // Preserve the status for the outer recovery loop as well.
        throw Object.assign(new Error('HLS request rejected'), { httpStatus: status })
      }
      if (attempt === maxAttempts || !(await timers.delay(pollIntervalMs))) return false
    }
    return false
  }

  async function waitForHlsStreamReady(sessionId, token) {
    cancelStreamReadiness()
    if (!sessionId || disposed) return false
    const controller = new AbortController()
    active = controller
    // A native transport can deliver a response after cancellation. Always
    // release the caller on time and let only this request own its timers.
    const cancelled = new Promise((resolve) => {
      controller.signal.addEventListener('abort', () => resolve(false), { once: true })
    })
    timers.schedule(() => controller.abort(), timeoutMs)
    try {
      return await Promise.race([poll(sessionId, token, controller.signal), cancelled])
    } finally {
      if (active === controller) cancelStreamReadiness()
    }
  }

  return { waitForHlsStreamReady, cancelStreamReadiness }
}
