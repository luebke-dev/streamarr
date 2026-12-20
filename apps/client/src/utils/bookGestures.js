export function bookGestures(turn) {
  let start
  let ignoreClickUntil = 0
  return {
    touchstart(e) {
      start = e.touches.length === 1 ? e.touches[0] : null
    },
    touchend(e) {
      const touch = e.changedTouches[0]
      if (!start || !touch) return
      const dx = touch.clientX - start.clientX
      const dy = touch.clientY - start.clientY
      start = null
      if (Math.abs(dx) < 48 || Math.abs(dx) < Math.abs(dy) * 1.5) return
      ignoreClickUntil = Date.now() + 500
      turn(dx < 0 ? 1 : -1)
    },
    click(e) {
      if (Date.now() < ignoreClickUntil || e.target.closest?.('a,button,input,select')) return
      const view = e.target.ownerDocument.defaultView
      if (view.getSelection()?.toString()) return
      // epub.js lays out all pages side by side in one wide, offset iframe.
      const frame = view.frameElement
      const x = frame
        ? (e.clientX + frame.getBoundingClientRect().left) /
          frame.ownerDocument.defaultView.innerWidth
        : e.clientX / view.innerWidth
      if (x < 0.2 || x > 0.8) turn(x < 0.2 ? -1 : 1)
    },
  }
}
