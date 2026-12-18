import { onMounted, onUnmounted, watch } from 'vue'
import { useWebSocket } from 'src/composables/useWebSocket'

export function usePlaybackEvents(refresh) {
  const ws = useWebSocket()
  let off, timer
  function schedule() {
    if (timer || document.hidden) return
    timer = setTimeout(() => {
      timer = null
      if (!document.hidden) void refresh()
    }, 250)
  }
  watch(ws.isConnected, schedule)
  onMounted(() => {
    off = ws.on('admin_playbacks_changed', schedule)
  })
  onUnmounted(() => {
    clearTimeout(timer)
    off?.()
  })
  return ws.isConnected
}
