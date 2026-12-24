import { onActivated, onBeforeUnmount, onDeactivated, onMounted } from 'vue'
import { useInterval } from 'src/shared/composables/useInterval'

// A single schedule per open view. Do not accumulate requests in background
// tabs, while the app is suspended or when the previous read is still pending.
export function useAdminRefresh(
  read,
  intervalMs = 30000,
  { enabled = () => true, immediate = false, pause = () => {}, onShow = read } = {},
) {
  let active = false
  let pending = false
  const visible = () => active && !document.hidden

  async function run(action = read) {
    if (!visible() || pending || !enabled()) return
    pending = true
    try {
      await action()
    } finally {
      pending = false
    }
  }

  const timer = useInterval(run, intervalMs)
  function sync() {
    if (!visible()) {
      timer.stop()
      pause()
    } else {
      timer.start()
      void run(onShow)
    }
  }
  function stop() {
    active = false
    sync()
  }
  onMounted(() => {
    active = true
    document.addEventListener('visibilitychange', sync)
    if (visible()) timer.start()
    if (immediate) void run(onShow)
  })
  onActivated(() => {
    if (active) return
    active = true
    sync()
  })
  onDeactivated(stop)
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', sync)
    stop()
  })
  return { visible }
}
