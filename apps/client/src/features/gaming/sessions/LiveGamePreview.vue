<template>
  <canvas ref="canvas" class="live-preview" aria-hidden="true" />
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { usePreviewVisibility } from 'src/shared/composables/usePreviewVisibility'
import { resolveWebSocketUrl } from 'src/features/gaming/streaming/gameSocket'

import { createPreviewDecoder, previewVideoAvailable } from './previewDecoder'
import { useHeroRate } from './useHeroRate'

const props = defineProps({
  sessionId: { type: String, required: true },
  ticket: { type: String, required: true },
  hero: Boolean,
  still: Boolean,
})
const canvas = ref(null)
const fps = useHeroRate(props.hero)
let allowVideo = props.hero && previewVideoAvailable()
let decoder
let visible = false
let captured = false
let socket
let context
let resize
let resizeTimer
let dimensions = ''

function viewport() {
  if (!props.hero) return ''
  const rect = canvas.value.getBoundingClientRect()
  const pixels = (value) => Math.min(8192, Math.ceil(value * (window.devicePixelRatio || 1)))
  const query = new URLSearchParams({
    width: pixels(rect.width || 1280),
    height: pixels(rect.height || 720),
    fps: fps.value,
  })
  if (allowVideo && !props.still) query.set('codec', 'h264')
  return '?' + query
}

function disconnect(clear = true) {
  const previous = socket
  socket = null
  decoder?.close()
  decoder = null
  previous?.close()
  if (clear && canvas.value) canvas.value.width = 0
}

function sync() {
  if (!visible) {
    captured = false
    disconnect()
    return
  }
  if (captured || socket || !context || !props.ticket || (!allowVideo && !window.createImageBitmap))
    return

  const ticket = props.ticket
  let ws
  try {
    const path = resolveWebSocketUrl('', encodeURIComponent(props.sessionId))
    dimensions = viewport()
    ws = new WebSocket(path + '/preview' + dimensions, ['coordinator', ticket])
  } catch {
    return
  }
  socket = ws
  if (allowVideo) ws.binaryType = 'arraybuffer'
  let decoding = false

  function paint(frame) {
    if (socket !== ws) return
    const el = canvas.value
    const width = frame.displayWidth ?? frame.width
    const height = frame.displayHeight ?? frame.height
    if (el.width !== width) el.width = width
    if (el.height !== height) el.height = height
    context.drawImage(frame, 0, 0)
    if (props.still) {
      captured = true
      disconnect(false)
    }
  }

  function fallback() {
    if (socket !== ws || !allowVideo) return
    allowVideo = false
    disconnect(false)
    sync()
  }

  ws.onmessage = async ({ data }) => {
    if (socket !== ws) return
    if (data instanceof ArrayBuffer) {
      const bytes = new Uint8Array(data)
      if (allowVideo && bytes[0] !== 0xff) {
        decoder ??= createPreviewDecoder(paint, fallback)
        decoder.push(bytes)
        return
      }
      // When no video encoder is available the same socket carries JPEGs.
      if (bytes[0] !== 0xff) return
      decoder?.close()
      decoder = null
      data = new Blob([data])
    }
    if (decoding || !(data instanceof Blob)) return
    decoding = true
    let frame
    try {
      frame = await createImageBitmap(data.slice(0, data.size, 'image/jpeg'))
      paint(frame)
    } catch {
      // Ignore a damaged JPEG. Each new frame is independently decodable.
    } finally {
      frame?.close()
      decoding = false
    }
  }
  ws.onclose = () => {
    if (socket !== ws) return
    // A one-minute lease can only be renewed with a fresh ticket.
    disconnect(false)
    if (ticket !== props.ticket) sync()
  }
}

function updateViewport() {
  clearTimeout(resizeTimer)
  resizeTimer = setTimeout(() => {
    if (!visible || !socket || dimensions === viewport()) return
    // Keep the last frame during rotation and network handoffs.
    disconnect(false)
    sync()
  }, 350)
}

watch(fps, updateViewport)
watch(
  () => props.still,
  () => {
    captured = false
    disconnect(false)
    sync()
  },
)
watch(() => props.ticket, sync)
onMounted(() => {
  context = canvas.value.getContext('2d')
  if (props.hero && window.ResizeObserver) {
    resize = new ResizeObserver(updateViewport)
    resize.observe(canvas.value)
  }
})
onBeforeUnmount(() => {
  clearTimeout(resizeTimer)
  resize?.disconnect()
})
usePreviewVisibility(canvas, (enabled) => {
  visible = enabled
  sync()
})
</script>

<style scoped>
.live-preview {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  pointer-events: none;
}
</style>
