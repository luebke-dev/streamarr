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

// Shared by the audio store and view-scoped video players.
export function createPlaybackRetry() {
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
  function dispose() {
    disposed = true
    cancel()
  }

  function schedule(restart) {
    if (disposed) return false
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
  return { schedule, cancel, waiting, dispose }
}

// At most one timer per player. New items invalidate pending attempts even on A -> B -> A.
export function usePlaybackRetry(guid) {
  const retry = createPlaybackRetry()
  watch(guid, retry.cancel, { flush: 'sync' })
  onScopeDispose(retry.dispose)
  return {
    schedule: (restart) => Boolean(guid.value) && retry.schedule(restart),
    cancel: retry.cancel,
    waiting: retry.waiting,
  }
}
