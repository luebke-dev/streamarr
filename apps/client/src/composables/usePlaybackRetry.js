import { onScopeDispose, ref, watch } from 'vue'

// Allow a server restart to outlast the first few failed reconnects.
export const playbackRetryDelays = [1000, 2000, 4000, 8000, 12000, 12000]

export function transportFailure({ errorCode, httpStatus, code, response } = {}) {
  const status = httpStatus || response?.status
  if (status) return [408, 429, 502, 503, 504].includes(status) || status === 500
  // Video.js network error, Media3 network disconnect/timeout and Axios transport failures.
  return (
    code === 2 ||
    errorCode === 2 ||
    [2001, 2002].includes(errorCode) ||
    ['ECONNABORTED', 'ERR_NETWORK', 'ETIMEDOUT'].includes(code)
  )
}

// At most one timer per player. New items invalidate pending attempts even on A -> B -> A.
export function usePlaybackRetry(guid) {
  const waiting = ref(false)
  let timer,
    attempts = 0,
    lastAttempt = 0,
    disposed = false
  function cancel() {
    clearTimeout(timer)
    waiting.value = false
    attempts = 0
  }
  watch(guid, cancel, { flush: 'sync' })
  onScopeDispose(() => {
    disposed = true
    cancel()
  })

  function schedule(restart) {
    if (disposed || !guid.value) return false
    if (waiting.value) return true
    if (Date.now() - lastAttempt > 60000) attempts = 0
    if (attempts === playbackRetryDelays.length) return false
    waiting.value = true
    timer = setTimeout(() => {
      waiting.value = false
      lastAttempt = Date.now()
      restart()
    }, playbackRetryDelays[attempts++])
    return true
  }
  return { schedule, cancel, waiting }
}
