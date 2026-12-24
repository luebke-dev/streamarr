/**
 * Lifecycle-safe setInterval composable.
 *
 * Returns `start` / `stop` / `isActive` and automatically clears the timer
 * when its component or effect scope is disposed. If `immediate` is true, the timer starts on mount.
 *
 * @param {() => void | Promise<void>} callback - Function invoked on each tick.
 * @param {number} intervalMs - Interval in milliseconds.
 * @param {object} [options]
 * @param {boolean} [options.immediate=false] - Start on mount.
 * @param {boolean} [options.runImmediately=false] - Invoke callback once right after start.
 * @returns {{ start: () => void, stop: () => void, isActive: import('vue').Ref<boolean> }}
 */
import { ref, onScopeDispose, onMounted } from 'vue'

export function useInterval(
  callback,
  intervalMs,
  { immediate = false, runImmediately = false } = {},
) {
  const isActive = ref(false)
  let timer = null
  let disposed = false

  function stop() {
    if (timer !== null) {
      clearInterval(timer)
      timer = null
    }
    isActive.value = false
  }

  function start() {
    if (disposed || timer !== null) return
    // An immediate callback can stop the timer before returning.
    timer = setInterval(callback, intervalMs)
    isActive.value = true
    if (runImmediately) {
      try {
        callback()
      } catch {
        // swallow — consumer handles its own errors
      }
    }
  }

  if (immediate) {
    onMounted(start)
  }
  onScopeDispose(() => {
    disposed = true
    stop()
  })

  return { start, stop, isActive }
}
