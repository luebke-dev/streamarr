<template>
  <div ref="pad" class="touch-pad" :class="{ 'fade-idle': fade }" @contextmenu.prevent>
    <div
      v-for="i in visibleSticks"
      :key="i"
      :data-move="modes[i] === 'stick' ? 'stick' + i : undefined"
      :style="{ ...stickStyle(i), '--lock-radius': radius }"
      class="stick"
      :aria-label="
        enabled[i] ? $t('playPage.stickLock', { stick: stickLabels[i] }) : stickLabels[i]
      "
      :class="[
        i ? 'right' : 'left',
        {
          held: [...held.values()].includes(i + 16),
          locked: locked[i],
          latchable: enabled[i],
          floating: modes[i] === 'floating',
        },
      ]"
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
        <template v-else>{{ stickLabels[i] }}</template>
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
        :class="['key-' + i, { held: buttons[i] || actionButtons.has(i) }]"
        @pointerdown.prevent="start($event, i)"
        @pointerup="end"
        @pointercancel="end"
        @lostpointercapture="end"
      >
        {{ labels[i] }}
      </button>
    </div>
    <TouchActions
      ref="actions"
      :blocked="actionsBlocked"
      :gcd-seconds="gcdSeconds"
      :positions="positions"
      :preview="preview"
      @key="sendKey"
      @pad="setActionButton"
    />
  </div>
</template>

<script setup>
import { padLabels as labels } from 'src/features/gaming/controllers/touchActions'
import TouchActions from './TouchActions.vue'
import { gamePosition } from 'src/features/gaming/controllers/useGameLayout'
import { computed, watch, ref, shallowReactive, onMounted, onBeforeUnmount } from 'vue'

const props = defineProps({
  positions: { type: Object, default: () => ({}) },
  fade: Boolean,
  preview: Boolean,
  actionsBlocked: Boolean,
  gcdSeconds: Number,
  leftControl: { type: String, default: 'stick' },
  movementSpeed: { type: Number, default: 1 },
  rightControl: { type: String, default: 'stick' },
  speed: { type: Number, default: 1 },
  lockLeft: { type: Boolean, default: true },
  lockRight: { type: Boolean, default: true },
  lockRadius: { type: Number, default: 150 },
})
const emit = defineEmits(['input', 'toggle-toolbar', 'key'])
const actions = ref(null)
function sendKey(code, down) {
  emit('key', code, down)
}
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
const held = shallowReactive(new Map())
const locked = ref([false, false])
const pad = ref(null)
const stickLabels = ['L', 'R']
const modes = computed(() => [props.leftControl, props.rightControl])
const origins = ref([null, null])
const visibleSticks = computed(() =>
  [0, 1].filter((i) => ['stick', 'floating'].includes(modes.value[i])),
)
function stickStyle(i) {
  const point = props.positions['stick' + i]
  if (modes.value[i] !== 'floating') return gamePosition(point)
  const origin = origins.value[i]
  return {
    visibility: origin ? 'visible' : 'hidden',
    left: (origin?.x || 0) + 'px',
    top: (origin?.y || 0) + 'px',
    right: 'auto',
    bottom: 'auto',
    transform: 'translate(-50%, -50%) scale(' + (point?.size || 100) / 100 + ')',
  }
}
const enabled = computed(() => [props.lockLeft, props.lockRight])
const radius = computed(() => Math.min(220, Math.max(110, props.lockRadius)) / 100)
watch(enabled, (states) => {
  for (const [stick, active] of states.entries()) {
    if (active || !locked.value[stick]) continue
    locked.value[stick] = false
    if (![...held.values()].includes(stick + 16)) {
      origins.value[stick] = null
      axes.value.splice(stick * 2, 2, 0, 0)
      publish()
    }
  }
})

// Keep touch controls independent of overlapping shortcut presses.
const actionButtons = shallowReactive(new Set())
function setActionButton(index, down) {
  if (down) actionButtons.add(index)
  else actionButtons.delete(index)
  if (!buttons.value[index]) publish()
}
function publish() {
  if (props.preview) return
  const pressed = buttons.value.map((down, i) => down || actionButtons.has(i))
  emit('input', {
    buttons: pressed,
    sticks: [...axes.value],
    triggers: [6, 7].map((i) => (pressed[i] ? 255 : 0)),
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
  deflect(i - 16, x, y, rect.width, e.type === 'pointermove')
}
function deflect(stick, x, y, width, dragging) {
  const r = Math.hypot(x, y)
  // The dashed guide and the gesture use the same multiple of the stick radius.
  if (enabled.value[stick] && dragging && width > 0) {
    const threshold = (width / 2) * radius.value
    if (r >= threshold) locked.value[stick] = true
    else if (r < threshold - width * 0.08) locked.value[stick] = false
  }
  const scale = !r || r < width * 0.06 ? 0 : 1 / Math.max(r, width * 0.3)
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
// Each finger owns the side where it started, even after crossing the middle.
const gestures = [null, null]
function center(i) {
  clearTimeout(gestures[i]?.timer)
  if (!axes.value[2 * i] && !axes.value[2 * i + 1]) return
  axes.value.splice(2 * i, 2, 0, 0)
  publish()
}
function stickGesture(e, surface) {
  if (e.type === 'pointerdown') {
    if (!surface || e.pointerType !== 'touch') return false
    const rect = e.currentTarget.getBoundingClientRect()
    const i = e.clientX < rect.left + rect.width / 2 ? 0 : 1
    const floating = modes.value[i] === 'floating'
    if (!floating && modes.value[i] !== 'swipe') return false
    if (gestures[i]) return true
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    const speed = i ? props.speed : props.movementSpeed
    const g = {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      time: e.timeStamp,
      sample: e.timeStamp,
      primary: e.isPrimary,
      moving: false,
      speed,
      floating,
      unlock: locked.value[i],
      threshold: floating ? 6 : Math.min(6, Math.max(3, 18 / speed)),
    }
    gestures[i] = g
    if (floating) {
      const area = pad.value.getBoundingClientRect()
      origins.value[i] = { x: g.x - area.left, y: g.y - area.top }
      g.width = pad.value
        .querySelector(i ? '.stick.right' : '.stick.left')
        .getBoundingClientRect().width
      locked.value[i] = false
      center(i)
    }
    return true
  }
  const i = gestures.findIndex((g) => g && g.id === e.pointerId)
  if (i < 0) return false
  const g = gestures[i]
  const dx = e.clientX - g.x,
    dy = e.clientY - g.y
  if (e.type === 'pointermove') {
    if (!g.moving && Math.hypot(dx, dy) < g.threshold) return true
    g.moving = true
    if (g.floating) {
      deflect(i, dx, dy, g.width, true)
      return true
    }
    // Swipe velocity sets stick travel. Stop when the finger rests.
    const ms = Math.max(4, Math.min(50, e.timeStamp - g.sample))
    const scale = 1 / Math.max(Math.hypot(dx, dy), (ms * 0.65) / g.speed)
    axes.value.splice(2 * i, 2, dx * scale, dy * scale)
    publish()
    clearTimeout(g.timer)
    g.timer = setTimeout(() => center(i), 50)
    g.sample = e.timeStamp
    g.x = e.clientX
    g.y = e.clientY
  } else {
    if (
      e.type === 'pointerup' &&
      g.primary &&
      !g.unlock &&
      !g.moving &&
      Math.hypot(dx, dy) < g.threshold &&
      e.timeStamp - g.time < 350
    )
      emit('toggle-toolbar')
    if (e.type !== 'pointerup' || !locked.value[i]) {
      locked.value[i] = false
      origins.value[i] = null
      center(i)
    }
    gestures[i] = null
  }
  return true
}
watch(modes, reset)
function reset() {
  actions.value?.reset()
  if (!actionButtons.size && !gestures.some(Boolean) && !held.size && !locked.value.some(Boolean))
    return
  actionButtons.clear()
  for (const gesture of gestures) clearTimeout(gesture?.timer)
  gestures.fill(null)
  origins.value.fill(null)
  locked.value.fill(false)
  held.clear()
  buttons.value.fill(false)
  axes.value.fill(0)
  publish()
}
defineExpose({ reset, stickGesture })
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
// Removing the animation on press immediately restores the selected opacity.
// Releasing the control restarts its delay independently of other fingers.
.fade-idle {
  :deep(.custom-action:not(.held)),
  button:not(.held),
  .stick:not(.floating, .locked, .held) {
    animation: dim-idle 400ms ease 3s forwards;
  }
}
@keyframes dim-idle {
  to {
    opacity: 0.28;
  }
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
.stick.floating {
  pointer-events: none;
}
.stick.latchable:is(.held, .floating):not(.locked)::before {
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
