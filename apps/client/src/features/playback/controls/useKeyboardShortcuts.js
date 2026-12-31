// useKeyboardShortcuts — registers a global keydown handler that is
// suppressed when focus is in an editable element (input/textarea/contenteditable).
// `bindings` is a map of key -> handler. The 'preventDefault' flag is on by default.
import { onMounted, onBeforeUnmount } from 'vue'

const isEditableTarget = (target) => {
  if (!target) return false
  const tag = target.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (target.isContentEditable) return true
  if (target.getAttribute?.('role') === 'slider') return true
  if (target.closest?.('.q-slider')) return true
  return false
}

export function useKeyboardShortcuts(bindings, { preventDefault = true, enabled, onAction } = {}) {
  const onKeydown = (e) => {
    if (
      e.defaultPrevented ||
      e.ctrlKey ||
      e.altKey ||
      e.metaKey ||
      (enabled && !enabled()) ||
      isEditableTarget(e.target) ||
      (e.key === ' ' && e.target.closest?.('button:focus-visible')) ||
      document.querySelector('.q-menu,.q-dialog__inner')
    )
      return
    const handler = bindings[e.key]
    if (!Object.hasOwn(bindings, e.key)) return
    onAction?.()
    if (preventDefault) e.preventDefault()
    handler(e)
  }

  onMounted(() => {
    document.addEventListener('keydown', onKeydown)
  })

  onBeforeUnmount(() => {
    document.removeEventListener('keydown', onKeydown)
  })
}
