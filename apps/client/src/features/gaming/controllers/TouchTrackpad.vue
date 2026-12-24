<template>
  <div class="trackpad" @contextmenu.prevent>
    <div
      class="surface"
      @pointerdown="start"
      @pointermove="move"
      @pointerup="end"
      @pointercancel="cancel"
      @lostpointercapture="cancel"
    />
    <button
      v-for="button in [0, 2]"
      :key="button"
      :data-move="'mouse' + button"
      :style="gamePosition(positions['mouse' + button])"
      type="button"
      @pointerdown.prevent="hold($event, button)"
      @lostpointercapture="release"
      @pointerup="release"
      @pointercancel="release"
    >
      {{ button === 0 ? 'L' : 'R' }}
    </button>
  </div>
</template>
<script setup>
import { gamePosition } from 'src/features/gaming/controllers/useGameLayout'
import { onBeforeUnmount } from 'vue'
const emit = defineEmits(['move', 'button'])
const props = defineProps({
  positions: { type: Object, default: () => ({}) },
  speed: { type: Number, default: 1 },
})
let finger = null
const buttons = new Map()
function start(e) {
  if (finger) return
  e.currentTarget.setPointerCapture(e.pointerId)
  finger = { id: e.pointerId, x: e.clientX, y: e.clientY, distance: 0, time: e.timeStamp }
}
function move(e) {
  if (finger?.id !== e.pointerId) return
  const dx = e.clientX - finger.x,
    dy = e.clientY - finger.y
  finger.distance += Math.hypot(dx, dy)
  finger.x = e.clientX
  finger.y = e.clientY
  const speed = props.speed * (window.devicePixelRatio || 1)
  emit('move', dx * speed, dy * speed)
}
function end(e) {
  if (finger?.id !== e.pointerId) return
  if (finger.distance < 6 && e.timeStamp - finger.time < 350 && !buttons.size) {
    emit('button', 0, true)
    emit('button', 0, false)
  }
  finger = null
}
function cancel(e) {
  if (finger?.id === e.pointerId) finger = null
}
function hold(e, button) {
  if ([...buttons.values()].includes(button)) return
  e.currentTarget.setPointerCapture(e.pointerId)
  buttons.set(e.pointerId, button)
  emit('button', button, true)
}
function release(e) {
  if (!buttons.has(e.pointerId)) return
  emit('button', buttons.get(e.pointerId), false)
  buttons.delete(e.pointerId)
}
function reset() {
  finger = null
  for (const pointerId of buttons.keys()) release({ pointerId })
}
window.addEventListener('blur', reset)
onBeforeUnmount(() => {
  window.removeEventListener('blur', reset)
  reset()
})
</script>
<style scoped>
.trackpad,
.surface {
  position: absolute;
  inset: 0;
  touch-action: none;
  user-select: none;
}
.trackpad {
  pointer-events: none;
}
.surface,
button {
  pointer-events: auto;
}
button {
  position: absolute;
  z-index: 3;
  bottom: max(14px, env(safe-area-inset-bottom));
  left: 5%;
  width: 72px;
  height: 54px;
  border: 1px solid #fff6;
  border-radius: 18px;
  background: var(--game-glass, #08132999);
  color: white;
  font-weight: 600;
}
button + button {
  left: auto;
  right: 5%;
}
button:active {
  background: #1976d2;
}
</style>
