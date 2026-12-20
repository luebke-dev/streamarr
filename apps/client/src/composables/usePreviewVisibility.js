import { onActivated, onBeforeUnmount, onDeactivated, onMounted } from 'vue'

// Both kinds of preview stop work when the carousel scrolls past the card.
export function usePreviewVisibility(element, change) {
  const motion = window.matchMedia?.('(prefers-reduced-motion: reduce)')
  const connection = navigator.connection
  let observer
  let active = true
  let visible = false
  function sync() {
    change(active && visible && !document.hidden && !motion?.matches && !connection?.saveData)
  }
  onMounted(() => {
    if (!window.IntersectionObserver) return
    observer = new IntersectionObserver((entries) => {
      visible = entries[entries.length - 1].isIntersecting
      sync()
    })
    observer.observe(element.value)
    document.addEventListener('visibilitychange', sync)
    motion?.addEventListener?.('change', sync)
    connection?.addEventListener?.('change', sync)
  })
  onActivated(() => {
    active = true
    sync()
  })
  onDeactivated(() => {
    active = false
    sync()
  })
  onBeforeUnmount(() => {
    active = false
    observer?.disconnect()
    document.removeEventListener('visibilitychange', sync)
    motion?.removeEventListener?.('change', sync)
    connection?.removeEventListener?.('change', sync)
    sync()
  })
}
