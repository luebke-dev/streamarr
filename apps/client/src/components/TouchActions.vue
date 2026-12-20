<template>
  <button
    v-for="[id, action] in actions"
    :key="id"
    class="custom-action"
    :data-move="id"
    :data-aura="active?.id === id ? state : undefined"
    :aria-label="action.name || caption(action.items[0])"
    :style="gamePosition(action)"
    :class="{ held: pressed(id) || running.has(id), repeating: running.has(id) }"
    :aria-pressed="action.items.some(repeatDelay) ? running.has(id) : undefined"
    type="button"
    tabindex="-1"
    @pointerdown.prevent="down($event, id, action)"
    @pointermove="move"
    @pointerup="end"
    @pointercancel="end"
    @lostpointercapture="end"
    @contextmenu.prevent
  >
    <small v-if="active?.id === id">{{ $t('playPage.aura.' + state) }}</small>
    <small v-else-if="running.has(id)">
      <i class="mdi mdi-stop-circle-outline" />
      {{ action.script ? action.items.length + '×' : intervalLabel(running.get(id).entry) }}
    </small>
    <small v-else-if="action.script"><i class="mdi mdi-repeat" /> {{ action.items.length }}×</small>
    <small v-else-if="!isWheel(action) && repeatDelay(action.items[0])"
      ><i class="mdi mdi-repeat" /> {{ intervalLabel(action.items[0]) }}</small
    >
    <strong v-if="active?.id === id">{{ caption(active.entry) }}</strong>
    <i
      v-else-if="actionIcons.includes(action.icon)"
      class="mdi custom-icon"
      :class="'mdi-' + action.icon"
    />
    <i v-else-if="isWheel(action) && !running.has(id)" class="mdi mdi-chart-donut" />
    <span
      v-if="
        active?.id !== id && (!action.icon || action.name || (running.has(id) && isWheel(action)))
      "
      >{{
        running.has(id) && isWheel(action)
          ? caption(running.get(id).entry)
          : action.name || caption(action.items[0])
      }}</span
    >
  </button>
  <div v-if="pending" class="aura-prompt" role="dialog" @pointerdown.stop @pointerup.stop>
    <div>
      <strong>{{ caption(pending.entry) }}</strong>
      <p>{{ $t('playPage.aura.confirm') }}</p>
      <button @click.stop="stopAura">{{ $t('playPage.profileCancel') }}</button>
      <button @click.stop="accept">{{ $t('playPage.aura.enable') }}</button>
    </div>
  </div>
  <div
    v-if="wheel"
    class="wheel"
    :style="{ left: wheel.cx + 'px', top: wheel.cy + 'px', '--radius': wheel.radius + 'px' }"
  >
    <div
      v-for="(entry, i) in wheel.items"
      :key="i"
      :class="{ chosen: wheel.index === i }"
      :style="
        slot(wheel.directions ? wheel.directions[i] : i, wheel.directions ? 4 : wheel.items.length)
      "
    >
      <i v-if="repeatDelay(entry)" class="mdi mdi-repeat" /> {{ caption(entry) }}
    </div>
    <strong>{{ wheel.index < 0 ? '×' : caption(wheel.items[wheel.index]) }}</strong>
  </div>
</template>
<script setup>
import { computed, ref, shallowReactive, onBeforeUnmount, watch } from 'vue'
import { createActionQueue } from 'src/utils/touchActionQueue'
import { useAuraWatch } from 'src/composables/useAuraWatch'
import { gamePosition } from 'src/composables/useGameLayout'
import {
  actionEntries,
  actionIcons,
  isWheel,
  caption,
  chord,
  sector,
  padCodes,
  repeatDelay,
  isShoulder,
  triggerLeadMs,
} from 'src/utils/touchActions'
const props = defineProps({
  positions: { type: Object, required: true },
  preview: Boolean,
  blocked: Boolean,
  gcdSeconds: Number,
})
const emit = defineEmits(['key', 'pad'])
const actions = computed(() => actionEntries(props.positions))
const fingers = shallowReactive(new Map())
const pressed = (id) => [...fingers.values()].some((p) => p.id === id)
const wheel = ref(null)
// Multiple fingers may hold the same modifier. Release it after the last chord.
const counts = new Map()
const activePresses = new Set()
function intervalLabel(entry) {
  return (
    (entry.repeatMinSeconds != null ? entry.repeatMinSeconds + '–' : '') +
    entry.repeatSeconds +
    ' s'
  )
}
function send(code, down) {
  const button = padCodes.indexOf(code)
  if (button >= 0) emit('pad', button, down)
  else emit('key', code, down)
}
function fire(keys, down) {
  if (props.preview && down) return
  for (const code of down ? keys : [...keys].reverse()) {
    const n = counts.get(code) || 0
    if (down) {
      counts.set(code, n + 1)
      if (!n) send(code, true)
    } else if (n === 1) {
      counts.delete(code)
      send(code, false)
    } else if (n > 1) counts.set(code, n - 1)
  }
}
// Separate modifier edges by more than a frame even at 20 FPS. A short
// tap must still register, but cancellation must never fire a pending key.
function press(keys, tap = false, done, onMain) {
  if (props.preview || props.blocked) return
  const split = keys.findIndex((code) => !isShoulder(code))
  const modifiers = split > 0 ? keys.slice(0, split) : []
  const main = keys.slice(modifiers.length)
  const stagger = modifiers.length > 0
  let timer,
    down = false,
    released = tap,
    minimumPassed = !stagger
  function finish() {
    if (!activePresses.delete(release)) return
    clearTimeout(timer)
    if (down) fire(main, false)
    fire(modifiers, false)
    done?.()
  }
  function release(cancel = false) {
    if (cancel || !stagger) return finish()
    released = true
    if (!minimumPassed || !down) return
    down = false
    fire(main, false)
    timer = setTimeout(finish, 60)
  }
  function startMain() {
    if (props.blocked || document.hidden) return finish()
    down = true
    onMain?.()
    fire(main, true)
    if (stagger) {
      timer = setTimeout(() => {
        minimumPassed = true
        if (released) release()
      }, 100)
    } else if (tap) timer = setTimeout(finish, 85)
  }
  activePresses.add(release)
  if (stagger) {
    fire(modifiers, true)
    timer = setTimeout(startMain, triggerLeadMs)
  } else startMain()
  return release
}
// Timers are local to the mounted overlay. Running state is never persisted.
const running = shallowReactive(new Map())
const blocked = () => props.preview || props.blocked || document.hidden
const queue = createActionQueue({ press, blocked, gcdSeconds: () => props.gcdSeconds })
function stopRepeat(id) {
  const job = running.get(id)
  if (!job) return
  running.delete(id)
  queue.cancel(job)
}
function startRepeat(id, entries) {
  if (
    !entries.length ||
    entries.some((e) => !repeatDelay(e)) ||
    props.preview ||
    props.blocked ||
    document.hidden
  )
    return
  const job = { entry: entries[0], items: props.positions[id].items }
  running.set(id, job)
  queue.enqueue(job, entries, {
    gapSeconds: entries.length > 1 ? props.positions[id].gapSeconds : undefined,
  })
}
const {
  active,
  pending,
  state,
  stop: stopAura,
  select,
  accept,
} = useAuraWatch(blocked, (job, once) => queue.enqueue(job, [job.entry], { once }))
function down(e, id, action) {
  if (props.blocked || pending.value) return
  if (running.has(id)) return stopRepeat(id)
  if (pressed(id) || fingers.has(e.pointerId)) return
  const radial = isWheel(action)
  if (radial && wheel.value) return
  const el = e.currentTarget
  el.setPointerCapture(e.pointerId)
  if (!radial && repeatDelay(action.items[0])) {
    fingers.set(e.pointerId, { id, repeat: action.items })
    return
  }
  if (!radial) {
    fingers.set(e.pointerId, { id, direct: true, release: press(chord(action.items[0])) })
    return
  }
  fingers.set(e.pointerId, { id })
  const r = el.offsetParent.getBoundingClientRect()
  const radius = Math.min(116, r.width / 2, r.height / 2)
  const clamp = (n, max) => Math.max(radius, Math.min(max - radius, n))
  const cx = clamp(e.clientX - r.left, r.width)
  const cy = clamp(e.clientY - r.top, r.height)
  const directions = action.items.map((entry) =>
    ['Pad12', 'Pad15', 'Pad13', 'Pad14'].indexOf(entry.code),
  )
  wheel.value = {
    directions:
      action.items.every((entry) => entry.aura) &&
      !directions.includes(-1) &&
      new Set(directions).size === directions.length
        ? directions
        : null,
    pointer: e.pointerId,
    items: action.items,
    index: -1,
    radius,
    cx,
    cy,
    centerX: r.left + cx,
    centerY: r.top + cy,
    x: e.clientX,
    y: e.clientY,
  }
}
function move(e) {
  const w = wheel.value
  if (w?.pointer !== e.pointerId) return
  // At screen edges the wheel shifts inward. Hit-test the displayed sectors.
  w.index =
    Math.hypot(e.clientX - w.x, e.clientY - w.y) < 12
      ? -1
      : sector(e.clientX - w.centerX, e.clientY - w.centerY, w.directions ? 4 : w.items.length)
  if (w.directions) w.index = w.directions.indexOf(w.index)
}
function end(e) {
  const p = fingers.get(e.pointerId)
  if (!p) return
  fingers.delete(e.pointerId)
  if (p.repeat) {
    if (e.type === 'pointerup') startRepeat(p.id, p.repeat)
    return
  }
  if (p.direct) return p.release?.(e.type !== 'pointerup')
  if (e.type === 'pointerup') move(e)
  const w = wheel.value
  wheel.value = null
  if (active.value?.id === p.id && e.type === 'pointerup') stopAura()
  if (!props.preview && e.type === 'pointerup' && w?.index >= 0) {
    const entry = w.items[w.index]
    if (entry.aura && !entry.auraDisabled) return select(p.id, entry, w.items)
    if (repeatDelay(entry)) return startRepeat(p.id, [entry])
    const keys = chord(entry)
    if (padCodes.includes(entry.code)) return press(keys, true)
    fire(keys, true)
    fire(keys, false)
  }
}
function slot(i, n) {
  const a = (i * 2 * Math.PI) / n
  return { left: 50 + Math.sin(a) * 38 + '%', top: 50 - Math.cos(a) * 38 + '%' }
}
function reset() {
  queue.clear()
  stopAura()
  wheel.value = null
  fingers.clear()
  for (const id of running.keys()) stopRepeat(id)
  for (const release of activePresses) release(true)
  for (const code of [...counts.keys()].reverse()) send(code, false)
  counts.clear()
}
watch([() => props.preview, () => props.blocked], reset, { flush: 'sync' })
watch(actions, () => {
  for (const [id, job] of running) {
    if (props.positions[id]?.items !== job.items) stopRepeat(id)
  }
})
onBeforeUnmount(reset)
defineExpose({ reset })
</script>
<style scoped>
.custom-action {
  position: absolute;
  pointer-events: auto;
  touch-action: none;
  color: white;
  background: #091627b8;
  border: 1px solid #ffffff73;
  border-radius: 32%;
  min-width: 3.4em;
  width: max-content;
  max-width: 7em;
  height: 3.4em;
  font: 600 0.35em system-ui;
  display: grid;
  place-content: center;
  justify-items: center;
  text-shadow: 0 1px 3px #000;
  padding: 2px 6px;
  z-index: 1;
}
.aura-prompt {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  pointer-events: auto;
  background: #0009;
  z-index: 10;
  font: 15px/1.4 system-ui;
}
.aura-prompt div {
  background: #121924;
  color: white;
  border-radius: 16px;
  padding: 16px;
  width: min(90vw, 410px);
}
.aura-prompt button {
  color: white;
  background: #225080;
  border: 0;
  border-radius: 10px;
  padding: 10px;
  margin-right: 8px;
}
.custom-action[data-aura='present'] {
  border-color: #52df98;
}
.custom-action[data-aura='missing'],
.custom-action[data-aura='paused'] {
  border-color: #ffbe50;
  background: #402904dc;
}
.custom-icon {
  font-size: 1.35em;
  line-height: 1;
}
.custom-action:has(.custom-icon) span {
  font-size: 0.82em;
  line-height: 1;
}
.custom-action span,
.wheel div,
.wheel strong {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  max-width: 100%;
}
.custom-action.held,
.wheel .chosen {
  background: #1468bf;
  border-color: #65e6ff;
}
.custom-action.repeating {
  background: #803416;
  border-color: #ffc280;
}
.custom-action small {
  white-space: nowrap;
  font-size: 0.8em;
  line-height: 1.1;
}
.wheel {
  position: absolute;
  z-index: 5;
  pointer-events: none;
  transform: translate(-50%, -50%);
  width: calc(2 * var(--radius));
  aspect-ratio: 1;
  border-radius: 50%;
  background: radial-gradient(circle, #091524eb 27%, #172839e0 28%, #081323f5);
  color: white;
  border: 1px solid #ffffff66;
  font: 600 13px system-ui;
}
.wheel div,
.wheel strong {
  position: absolute;
  transform: translate(-50%, -50%);
  text-align: center;
}
.wheel div {
  border: 1px solid #ffffff55;
  background: #1a304a;
  border-radius: 12px;
  padding: 7px 3px;
  width: 23%;
}
.wheel strong {
  top: 50%;
  left: 50%;
  max-width: 43%;
  color: #95e4ff;
}
</style>
