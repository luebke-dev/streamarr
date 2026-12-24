<template>
  <canvas ref="canvas" class="live-preview" aria-hidden="true" />
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import { usePreviewVisibility } from 'src/shared/composables/usePreviewVisibility'
import { resolveWebSocketUrl } from 'src/features/gaming/streaming/gameSocket'

const props = defineProps({
  sessionId: { type: String, required: true },
  ticket: { type: String, required: true },
})
const canvas = ref(null)
let visible = false
let socket
let context

function disconnect() {
  const previous = socket
  socket = null
  previous?.close()
  if (canvas.value) canvas.value.width = 0
}

function sync() {
  if (!visible) {
    disconnect()
    return
  }
  if (socket || !context || !props.ticket) return

  const ticket = props.ticket
  let ws
  try {
    const path = resolveWebSocketUrl('', encodeURIComponent(props.sessionId))
    ws = new WebSocket(path + '/preview', ['coordinator', ticket])
  } catch {
    return
  }
  socket = ws
  let decoding = false
  ws.onmessage = async ({ data }) => {
    if (socket !== ws || decoding || !(data instanceof Blob)) return
    decoding = true
    let frame
    try {
      frame = await createImageBitmap(data.slice(0, data.size, 'image/jpeg'))
      if (socket !== ws) return
      const el = canvas.value
      if (el.width !== frame.width) el.width = frame.width
      if (el.height !== frame.height) el.height = frame.height
      context.drawImage(frame, 0, 0)
    } catch {
      // Ignore a damaged JPEG. Each new frame is independently decodable.
    } finally {
      frame?.close()
      decoding = false
    }
  }
  ws.onclose = () => {
    if (socket !== ws) return
    socket = null
    // A one-minute lease can only be renewed with a fresh ticket.
    if (ticket !== props.ticket) sync()
    else disconnect()
  }
}

watch(() => props.ticket, sync)
onMounted(() => {
  if (window.createImageBitmap) context = canvas.value.getContext('2d')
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
