import { onBeforeUnmount } from 'vue'

// A toolbar request takes one touch immediately. Otherwise only unclaimed
// game surface touches may start the long-press timer.
export function gameLensGesture(draw, hide, claim) {
  let finger, timer, refresh
  function reset() {
    clearTimeout(timer)
    clearInterval(refresh)
    if (finger?.active) hide()
    finger = null
  }
  function handle(e, surface, immediate = false) {
    if (e.type === 'pointerdown') {
      if (finger || !surface || e.pointerType !== 'touch') return false
      const { pointerId: id, clientX: x, clientY: y } = e
      finger = { id, x, y, active: false }
      e.currentTarget.setPointerCapture?.(id)
      const activate = () => {
        finger.active = true
        claim(id)
        let previous
        const update = () => {
          draw(finger.x, finger.y, previous?.x === finger.x && previous?.y === finger.y)
          previous = { x: finger.x, y: finger.y }
        }
        update()
        refresh = setInterval(update, 50)
      }
      if (immediate) activate()
      else timer = setTimeout(activate, 450)
      return immediate
    }
    if (!finger || e.pointerId !== finger.id) return false
    const active = finger.active
    if (e.type !== 'pointermove') reset()
    else if (active) {
      finger.x = e.clientX
      finger.y = e.clientY
    } else if (Math.hypot(e.clientX - finger.x, e.clientY - finger.y) >= 3) reset()
    return active
  }
  return { handle, reset }
}

export function useGameLens(video, native, claim) {
  let canvas, usingNative
  function hide() {
    if (usingNative) native({})
    usingNative = false
    canvas?.remove()
    canvas = null
  }
  function draw(x, y, refresh) {
    const el = video.value
    if (!el) return hide()
    if (native && document.body.classList.contains('streamarr-native-video')) {
      canvas?.remove()
      canvas = null
      usingNative = true
      native({ x: x / innerWidth, y: y / innerHeight, refresh })
      return
    }
    if (usingNative) hide()
    if (!el.videoWidth || !el.videoHeight || el.readyState < 2) return
    const r = el.getBoundingClientRect()
    const fit = Math.min(r.width / el.videoWidth, r.height / el.videoHeight)
    if (!fit) return
    const width = Math.min(216, r.width),
      height = Math.min(104, r.height)
    if (!canvas) {
      canvas = document.createElement('canvas')
      canvas.className = 'game-lens'
      canvas.width = width * devicePixelRatio
      canvas.height = height * devicePixelRatio
      canvas.style.width = width + 'px'
      canvas.style.height = height + 'px'
      el.after(canvas)
    }
    const clamp = (value, max) => Math.max(0, Math.min(value, max))
    const localX = x - r.left,
      localY = y - r.top
    canvas.style.left = clamp(localX - width / 2, r.width - width) + 'px'
    canvas.style.top =
      clamp(localY < height + 50 ? localY + 40 : localY - height - 40, r.height - height) + 'px'
    const w = width / fit / 2.5,
      h = height / fit / 2.5
    const sx = clamp((localX - r.width / 2) / fit + (el.videoWidth - w) / 2, el.videoWidth - w)
    const sy = clamp((localY - r.height / 2) / fit + (el.videoHeight - h) / 2, el.videoHeight - h)
    canvas.getContext('2d').drawImage(el, sx, sy, w, h, 0, 0, canvas.width, canvas.height)
  }
  const lens = gameLensGesture(draw, hide, claim)
  window.addEventListener('blur', lens.reset)
  document.addEventListener('visibilitychange', lens.reset)
  onBeforeUnmount(() => {
    lens.reset()
    window.removeEventListener('blur', lens.reset)
    document.removeEventListener('visibilitychange', lens.reset)
  })
  return lens
}
