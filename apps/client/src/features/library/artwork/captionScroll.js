// Pool observers for a whole library. A row outside the viewport needs
// neither layout measurements nor a running text animation.
let visible
let sizes

function measure(entries) {
  const lines = new Set(entries.map(({ target }) => target.closest('.caption-line')))
  for (const line of lines) {
    if (!line?.isConnected || !line.firstElementChild) continue
    const text = line.firstElementChild
    const overflow = text.offsetWidth - line.clientWidth
    text.classList.toggle('is-scrolling', overflow > 1 && line.clientWidth > 0)
    if (overflow <= 1 || !line.clientWidth) {
      text.style.removeProperty('--caption-travel')
      text.style.removeProperty('--caption-period')
      continue
    }
    text.style.setProperty('--caption-travel', -overflow + 'px')
    // Move at 24 CSS pixels per second and linger at both ends.
    text.style.setProperty('--caption-period', Math.max(2.5, overflow / 19.2) + 's')
  }
}

function stop(line) {
  sizes?.unobserve(line)
  const text = line.firstElementChild
  if (!text) return
  text.classList.remove('is-scrolling')
  sizes?.unobserve(text)
  text.style.removeProperty('--caption-travel')
  text.style.removeProperty('--caption-period')
}

export const vScrollCaption = {
  mounted(line) {
    if (typeof ResizeObserver === 'undefined' || typeof IntersectionObserver === 'undefined') return
    sizes ??= new ResizeObserver(measure)
    visible ??= new IntersectionObserver((entries) => {
      for (const { target, isIntersecting } of entries) {
        if (isIntersecting && target.isConnected && target.firstElementChild) {
          sizes.observe(target)
          sizes.observe(target.firstElementChild)
        } else stop(target)
      }
    })
    visible.observe(line)
  },
  beforeUnmount(line) {
    visible?.unobserve(line)
    stop(line)
  },
}
