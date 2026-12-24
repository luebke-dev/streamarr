import { nextTick } from 'vue'

export async function renderQr(canvas, content, signal) {
  const { default: QR } = await import('qrcode')
  await nextTick()
  if (signal.aborted || !canvas.value) return
  const el = canvas.value
  await QR.toCanvas(el, content, { width: 440, margin: 4 })
  // Keep the high-resolution bitmap. Responsive CSS sizes the square.
  el.style.removeProperty('width')
  el.style.removeProperty('height')
}
