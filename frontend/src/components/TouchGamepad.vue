<template>
  <div class="touch-pad" @contextmenu.prevent>
    <div
      v-for="(label, i) in ['L', 'R']"
      :key="label"
      :data-move="'stick' + i"
      :style="{ ...gamePosition(positions['stick' + i]), '--lock-radius': radius }"
      class="stick"
      :aria-label="enabled[i] ? $t('playPage.stickLock', { stick: label }) : label"
      :class="[i ? 'right' : 'left', { locked: locked[i], latchable: enabled[i] }]"
      @pointerdown.prevent="start($event, i + 16)"
      @pointermove="move"
      @pointerup="end"
      @pointercancel="end"
      @lostpointercapture="end"
    >
      <span
        :style="{
          transform: 'translate(' + axes[i * 2] * 55 + '%, ' + axes[i * 2 + 1] * 55 + '%)',
        }"
      >
        <i v-if="locked[i]" class="mdi mdi-lock" aria-hidden="true" />
        <template v-else>{{ label }}</template>
      </span>
    </div>
    <div
      v-for="group in groups"
      :key="group.name"
      :class="group.name"
      :data-move="group.cluster ? group.name : undefined"
      :style="group.cluster ? gamePosition(groupPosition(group)) : undefined"
    >
      <button
        v-for="i in group.keys"
        :key="i"
        :data-move="group.cluster ? undefined : 'button' + i"
        :style="group.cluster ? undefined : gamePosition(positions['button' + i])"
        type="button"
        tabindex="-1"
        :class="['key-' + i, { held: buttons[i] }]"
        @pointerdown.prevent="start($event, i)"
        @pointerup="end"
        @pointercancel="end"
        @lostpointercapture="end"
      >
        {{ labels[i] }}
      </button>
    </div>
  </div>
</template>

<script setup>
import { gamePosition } from 'src/composables/useGameLayout'
import { computed, watch, ref, onMounted, onBeforeUnmount } from 'vue'

const props = defineProps({
  positions: { type: Object, default: () => ({}) },
  lockLeft: { type: Boolean, default: true },
  lockRight: { type: Boolean, default: true },
  lockRadius: { type: Number, default: 150 },
})
const emit = defineEmits(['input'])
const labels = [
  'A',
  'B',
  'X',
  'Y',
  'LB',
  'RB',
  'LT',
  'RT',
  'View',
  'Menu',
  'L3',
  'R3',
  '▲',
  '▼',
  '◀',
  '▶',
]
const groups = [
  { name: 'abxy', cluster: true, keys: [0, 1, 2, 3] },
  { name: 'dpad', cluster: true, keys: [12, 13, 14, 15] },
  { name: 'single-keys', keys: [4, 5, 6, 7, 8, 9, 10, 11] },
]
function groupPosition(group) {
  // Give existing layouts a starting point near the previously moved button.
  return (
    props.positions[group.name] ??
    group.keys.map((i) => props.positions['button' + i]).find(Boolean)
  )
}
const buttons = ref(labels.map(() => false))
const axes = ref([0, 0, 0, 0])
const held = new Map()
const locked = ref([false, false])
const enabled = computed(() => [props.lockLeft, props.lockRight])
const radius = computed(() => Math.min(220, Math.max(110, props.lockRadius)) / 100)
watch(enabled, (states) => {
  for (const [stick, active] of states.entries()) {
    if (active || !locked.value[stick]) continue
    locked.value[stick] = false
    if (![...held.values()].includes(stick + 16)) {
      axes.value.splice(stick * 2, 2, 0, 0)
      publish()
    }
  }
})

function publish() {
  emit('input', {
    buttons: [...buttons.value],
    sticks: [...axes.value],
    triggers: [6, 7].map((i) => (buttons.value[i] ? 255 : 0)),
  })
}
function start(e, i) {
  if (held.has(e.pointerId) || [...held.values()].includes(i)) return
  e.currentTarget.setPointerCapture(e.pointerId)
  held.set(e.pointerId, i)
  if (i >= 16) {
    const stick = i - 16
    // A fresh touch stops a latched stick without sending a pulse in the tap direction.
    if (locked.value[stick]) {
      locked.value[stick] = false
      axes.value.splice(stick * 2, 2, 0, 0)
      return publish()
    }
    return move(e)
  }
  buttons.value[i] = true
  publish()
}
function move(e) {
  const i = held.get(e.pointerId)
  if (i == null || i < 16) return
  const rect = e.currentTarget.getBoundingClientRect()
  const x = e.clientX - rect.left - rect.width / 2
  const y = e.clientY - rect.top - rect.height / 2
  const r = Math.hypot(x, y)
  // The dashed guide and the gesture use the same multiple of the stick radius.
  const stick = i - 16
  if (enabled.value[stick] && e.type === 'pointermove' && rect.width > 0) {
    const threshold = (rect.width / 2) * radius.value
    if (r >= threshold) locked.value[stick] = true
    else if (r < threshold - rect.width * 0.08) locked.value[stick] = false
  }
  const scale = r < rect.width * 0.06 ? 0 : 1 / Math.max(r, rect.width * 0.3)
  axes.value.splice(stick * 2, 2, x * scale, y * scale)
  publish()
}
function end(e) {
  const i = held.get(e.pointerId)
  if (!held.delete(e.pointerId)) return
  if (i >= 16) {
    const stick = i - 16
    if (e.type === 'pointerup' && locked.value[stick]) return
    locked.value[stick] = false
    axes.value.splice(stick * 2, 2, 0, 0)
  } else buttons.value[i] = false
  publish()
}
function reset() {
  if (!held.size && !locked.value.some(Boolean)) return
  locked.value.fill(false)
  held.clear()
  buttons.value.fill(false)
  axes.value.fill(0)
  publish()
}
defineExpose({ reset })
onMounted(() => {
  window.addEventListener('blur', reset)
  document.addEventListener('visibilitychange', reset)
})
onBeforeUnmount(() => {
  window.removeEventListener('blur', reset)
  document.removeEventListener('visibilitychange', reset)
  reset()
})
</script>

<style scoped lang="scss">
.touch-pad {
  position: absolute;
  z-index: 2;
  inset: max(54px, env(safe-area-inset-top)) max(12px, env(safe-area-inset-right))
    max(12px, env(safe-area-inset-bottom)) max(12px, env(safe-area-inset-left));
  &.edge-controls {
    left: 0;
    right: 0;
  }
  margin-inline: var(--pad-inset, 0px);
  pointer-events: none;
  user-select: none;
  font-size: calc(min(9cqw, (100cqh - 72px) / 6.7, 46px) * var(--pad-scale, 1));
  -webkit-tap-highlight-color: transparent;
}
button,
.stick {
  position: absolute;
  touch-action: none;
  pointer-events: auto;
  border: 1px solid #ffffff66;
  border-radius: 50%;
  color: white;
  background: var(--game-glass, #08132985);
  text-shadow: 0 1px 3px black;
  display: grid;
  place-items: center;
  padding: 0;
}
button {
  font: bold 0.34em system-ui;
  width: 3em;
  height: 3em;
  &.held {
    background: #1468bfca;
    border-color: #65e6ff;
  }
}
.stick {
  width: 2.55em;
  height: 2.55em;
  bottom: 0;
  span {
    pointer-events: none;
    display: grid;
    place-items: center;
    width: 50%;
    height: 50%;
    border-radius: 50%;
    background: #ffffff33;
    font: bold 0.36em system-ui;
  }
}
.stick.latchable:active:not(.locked)::before {
  content: '';
  position: absolute;
  inset: -1px;
  pointer-events: none;
  border-radius: 50%;
  border: 1px dashed #ffffffaa;
  transform: scale(var(--lock-radius));
}
.stick.locked {
  border-color: #70dcff;
  box-shadow:
    inset 0 0 0 2px #70dcff88,
    0 0 10px #70dcff66;
  span {
    background: #1468bfca;
  }
}
.left {
  left: 0;
}
.right {
  right: 0;
}
.single-keys {
  display: contents;
}
.abxy,
.dpad {
  position: absolute;
  font-size: 0.34em;
  width: 7.8em;
  height: 7.7em;
  bottom: 8.35em;
  pointer-events: none;
  button {
    font-size: 1em;
  }
}
.abxy {
  right: 0;
}
.dpad {
  left: 0;
}
.key-0,
.key-13 {
  left: 2.4em;
  bottom: 0;
}
.key-3,
.key-12 {
  left: 2.4em;
  top: 0;
}
.key-1,
.key-15 {
  right: 0;
  top: 2.35em;
}
.key-2,
.key-14 {
  left: 0;
  top: 2.35em;
}
.key-0 {
  color: #95ffad;
}
.key-1 {
  color: #ff9696;
}
.key-2 {
  color: #81cfff;
}
.key-3 {
  color: #ffdd79;
}
.key-4,
.key-5,
.key-6,
.key-7,
.key-8,
.key-9 {
  width: 4em;
  border-radius: 1em;
}
.key-4 {
  left: 0;
  top: 0;
}
.key-5 {
  right: 0;
  top: 0;
}
.key-6 {
  left: 4.3em;
  top: 0;
}
.key-7 {
  right: 4.3em;
  top: 0;
}
.key-8 {
  right: 51%;
  bottom: 0;
}
.key-9 {
  left: 51%;
  bottom: 0;
}
.key-10 {
  left: 8em;
  bottom: 4em;
}
.key-11 {
  right: 8em;
  bottom: 4em;
}
</style>
