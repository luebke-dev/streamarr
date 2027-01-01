import { ref, watch, computed, onScopeDispose } from 'vue'
import { gameDrag } from 'src/features/gaming/controllers/useGameLayout'
import { getNativePlayer } from 'src/platform/nativePlayer'
import { readPreferences, writePreferences } from 'src/features/gaming/sessions/gamePreferences'

export function useGameVideoFrame(
  props,
  emit,
  { stored, episode, music, optionsOpen, waiting, togglePause, levels, adjust, persistVolume },
) {
  const transparency = ref(
    Number.isFinite(stored.pipTransparency) ? Math.max(0, Math.min(90, stored.pipTransparency)) : 0,
  )
  const sideBySide = ref((props.launchResolution ?? stored.resolution) === 'side-by-side')
  const hasSplitMode = computed(() =>
    Boolean(episode.value && !music.value && (props.embedded || props.browser)),
  )
  const compatibleGame = computed(() => {
    const [width, height] = (props.gameResolution || '').split(/[x×]/).map(Number)
    return height > 0 && Math.abs(width / height - 16 / 9) < 0.02
  })
  const split = computed(() => hasSplitMode.value && compatibleGame.value && sideBySide.value)
  watch(split, (active) => {
    resetFrame()
    emit('split', active)
  })
  const videoOpacity = computed(() => (split.value ? 1 : (100 - transparency.value) / 100))
  watch(transparency, (value) => writePreferences({ ...readPreferences(), pipTransparency: value }))
  watch(
    videoOpacity,
    (value) => {
      if (props.desktop) emit('video-opacity', value)
    },
    { immediate: true },
  )
  const moving = ref(false)
  function beginMove() {
    moving.value = true
    optionsOpen.value = false
  }
  function moveFrame(action) {
    if (split.value || props.locked || ['activate', 'back', 'guide'].includes(action)) {
      moving.value = false
      return
    }
    const { x = 1, y = 0, size = 100 } = props.frame || {}
    const clamp = (n) => Math.min(1, Math.max(0, n))
    emit('frame', {
      x: clamp(x + (action === 'left' ? -0.05 : action === 'right' ? 0.05 : 0)),
      y: clamp(y + (action === 'up' ? -0.05 : action === 'down' ? 0.05 : 0)),
      size: Math.max(
        50,
        Math.min(200, size + (action === 'rewind' ? -10 : action === 'forward' ? 10 : 0)),
      ),
    })
  }

  const frameSize = computed(() => props.frame?.size ?? 100)
  const large = computed(() => frameSize.value > 100)
  const target = ref(null)
  const location = ref(null)
  const framePoint = computed(() => location.value ?? { x: props.frame?.x, y: props.frame?.y })
  let drag = null
  let tapTimer
  const volumeGesture = ref(false)
  function cancelTap() {
    clearTimeout(tapTimer)
    tapTimer = null
  }

  watch(
    () => props.locked,
    (locked) => {
      cancelTap()
      if (!locked) return
      moving.value = false
      if (drag) drag.point = null
      location.value = null
    },
  )
  function grab(e) {
    if (split.value || drag) return
    e.currentTarget.setPointerCapture(e.pointerId)
    const box = e.currentTarget.getBoundingClientRect()
    drag = {
      edge: !props.desktop && e.clientX >= box.left + box.width * 0.75,
      volume: levels.value.pipVideoVolume,
      height: Math.max(100, box.height),
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      point: props.locked ? null : gameDrag(e.currentTarget, e),
    }
  }
  function move(e) {
    if (drag?.id !== e.pointerId) return
    if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 6) return
    if (!drag.moved) {
      cancelTap()
      volumeGesture.value = drag.edge && Math.abs(e.clientY - drag.y) > Math.abs(e.clientX - drag.x)
    }
    drag.moved = true
    if (volumeGesture.value) {
      const level = Math.round(drag.volume + (100 * (drag.y - e.clientY)) / drag.height)
      adjust('pipVideoVolume', Math.min(100, Math.max(0, level)), false)
      return
    }
    if (drag.point && !props.locked) location.value = drag.point(e)
  }
  function release(e) {
    if (drag?.id !== e.pointerId) return
    if (!props.locked && location.value && e.type === 'pointerup')
      emit('frame', { ...props.frame, ...location.value })
    if (!drag.moved && e.type === 'pointerup') {
      if (tapTimer) {
        cancelTap()
        if (!waiting.value) togglePause()
      } else
        tapTimer = setTimeout(() => {
          tapTimer = null
          emit('toggle-toolbar')
        }, 260)
    }
    if (volumeGesture.value) persistVolume('pipVideoVolume')
    resetGesture()
  }

  function resetGesture() {
    volumeGesture.value = false
    location.value = null
    drag = null
  }
  function resetFrame() {
    cancelTap()
    resetGesture()
    moving.value = false
  }
  watch(episode, resetFrame)
  onScopeDispose(resetFrame)

  // Keep the decoder aligned with the transparent touch target. Only the
  // WebRTC fallback paints the game inside the WebView and needs a cutout.
  function placeVideo() {
    if (props.desktop && !props.embedded) return
    const el = target.value
    if (!el?.parentElement || !episode.value) return
    el.style.translate = ''
    if (split.value) return
    let box = el.getBoundingClientRect()
    const bar = props.dock?.parentElement
    if (props.avoidToolbar && !props.editing && !location.value && bar) {
      const tools = bar.getBoundingClientRect()
      const host = el.parentElement.getBoundingClientRect()
      if (box.left < tools.right && box.right > tools.left && box.top < tools.bottom + 8) {
        const shift = Math.min(host.bottom - box.bottom, tools.bottom + 8 - box.top)
        el.style.translate = '0 ' + Math.max(0, shift) + 'px'
        box = el.getBoundingClientRect()
      }
    }
    if (props.embedded) {
      const host = el.parentElement.getBoundingClientRect()
      if (host.width && host.height)
        emit('preview-frame', {
          x: Math.min(1, Math.max(0, (box.left - host.left) / Math.max(1, host.width - box.width))),
          y: Math.min(1, Math.max(0, (box.top - host.top) / Math.max(1, host.height - box.height))),
          size: frameSize.value,
        })
      return
    }
    if (props.browser) return
    if (!box.width || !box.height) return
    const video = el.parentElement?.querySelector('.stream-video')
    // When WebRTC paints the game in front of Media3, blend the cutout instead.
    const webGame = Boolean(video?.srcObject)
    const bounds = {
      opacity: webGame ? 1 : videoOpacity.value,
      x: box.left / innerWidth,
      y: box.top / innerHeight,
      width: box.width / innerWidth,
      height: box.height / innerHeight,
    }
    getNativePlayer()
      ?.playbackExtras?.({ itemGuid: episode.value, bounds })
      .catch(() => {})
    if (!video) return
    video.style.mask = ''
    if (webGame && transparency.value > 0) {
      video.style.clipPath = ''
      const rect = video.getBoundingClientRect()
      const mask = `linear-gradient(rgba(0,0,0,${videoOpacity.value}) 0 0)`
      video.style.mask = `${mask} ${box.left - rect.left}px ${box.top - rect.top}px / ${box.width}px ${box.height}px no-repeat exclude, linear-gradient(black 0 0)`
      return
    }
    const rect = video.getBoundingClientRect()
    const x = box.left - rect.left + 'px',
      y = box.top - rect.top + 'px'
    const r = box.right - rect.left + 'px',
      b = box.bottom - rect.top + 'px'
    video.style.clipPath =
      'polygon(evenodd,0 0,100% 0,100% 100%,0 100%,0 0,' +
      [x + ' ' + y, r + ' ' + y, r + ' ' + b, x + ' ' + b, x + ' ' + y].join(',') +
      ')'
  }
  watch(
    [
      framePoint,
      split,
      videoOpacity,
      episode,
      frameSize,
      () => props.embedded,
      () => props.avoidToolbar,
      () => props.editing,
      () => props.dock,
    ],
    placeVideo,
    { flush: 'post' },
  )
  watch(
    [target, () => props.dock],
    ([el, dock], _, cleanup) => {
      if (!el?.parentElement) return
      const video = el.parentElement?.querySelector('.stream-video')
      const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(placeVideo)
      observer?.observe(el.parentElement)
      if (dock?.parentElement) observer?.observe(dock.parentElement)
      cleanup(() => {
        observer?.disconnect()
        if (video) {
          video.style.clipPath = ''
          video.style.mask = ''
        }
        resetGesture()
      })
    },
    { flush: 'post' },
  )

  function toggleSize() {
    emit('frame', { ...props.frame, size: large.value ? 100 : 150 })
  }
  return {
    split,
    hasSplitMode,
    sideBySide,
    compatibleGame,
    videoOpacity,
    transparency,
    frameSize,
    framePoint,
    moving,
    beginMove,
    moveFrame,
    volumeGesture,
    target,
    grab,
    move,
    release,
    resetFrame,
    toggleSize,
  }
}
