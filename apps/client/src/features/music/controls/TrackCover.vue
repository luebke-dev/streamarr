<template>
  <component
    :is="compact ? 'section' : 'div'"
    v-track-swipe.horizontal.prevent="pan"
    class="track-slide"
    :class="{ compact }"
    @click.capture="afterSwipe"
  >
    <div ref="stage" class="cover-stage">
      <div ref="rail" class="cover-rail" :style="{ transform: translate(offset) }">
        <div
          v-for="(face, i) in faces"
          :key="firstKey + i"
          class="cover"
          :style="i ? { transform: translate(side * stride) } : null"
          :aria-hidden="i ? 'true' : undefined"
          :inert="!!i || !!outgoing"
        >
          <component
            :is="compact ? 'button' : 'div'"
            class="art"
            :class="{ 'mini-cover': compact, video: face.track?.video }"
            :type="compact ? 'button' : undefined"
            :aria-label="compact ? $t('audioPlayer.open') + ' · ' + face.title : undefined"
            :disabled="compact ? !face.track && !player.remote : undefined"
            @click="compact && $emit('open')"
          >
            <img
              v-if="face.artwork"
              :src="face.artwork"
              :alt="i || compact ? '' : face.track?.albumTitle || face.title"
              draggable="false"
            />
            <q-icon v-else :name="placeholder" :size="compact ? '24px' : '100px'" />
          </component>
          <TrackIdentity
            v-if="compact && face.title"
            compact
            :track="face.track"
            :title="face.title"
            :device="device"
            @details="$emit('details', $event)"
          />
        </div>
      </div>
    </div>
    <slot />
  </component>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { TouchPan as vTrackSwipe } from 'quasar'
import { canSwipe, swipeStep } from './trackSwipe'
import TrackIdentity from './TrackIdentity.vue'

const props = defineProps({
  player: { type: Object, required: true },
  track: { type: Object, default: null },
  artwork: String,
  preview: Object,
  title: String,
  device: String,
  placeholder: { type: String, required: true },
  compact: Boolean,
  active: { type: Boolean, default: true },
})
const emit = defineEmits(['skip', 'preview', 'open', 'details'])
const stage = ref(null)
const rail = ref(null)
const offset = ref(0)
const side = ref(0)
const outgoing = shallowRef(null)
const firstKey = ref(0)
const motion = window.matchMedia?.('(prefers-reduced-motion: reduce)')
const stride = 105 // one cover plus a small gap, in percent
const translate = (percent) => 'translate3d(' + percent + '%, 0, 0)'
let animation
let origin
let width
let ignoreClickUntil = 0

const current = computed(() => {
  const { player } = props
  const source = player.currentTrack || player.requestedTrack
  return {
    // Receiver status is replaced on every tick, even within the same song.
    id: player.remote ? source?.guid || source?.title : source,
    track: props.track || source,
    artwork: props.artwork,
    title: props.title || source?.title,
  }
})

const faces = computed(() => {
  if (!side.value) return [current.value]
  const start = outgoing.value || current.value
  const next = props.preview
  const incoming =
    start.id !== current.value.id ? current.value : { ...next, title: next?.track?.title }
  return [start, incoming]
})

function reset() {
  if (animation) {
    animation.onfinish = null
    animation.cancel()
    animation = null
  }
  // Promote the incoming image in place, even for two songs with identical art.
  if (outgoing.value) firstKey.value++
  origin = null
  if (side.value) emit('preview', 0)
  offset.value = side.value = 0
  outgoing.value = null
}

function canAnimate() {
  return props.active && !motion?.matches && rail.value?.animate
}

function slide(step, from) {
  if (!canAnimate() || (!step && !offset.value)) return reset()
  if (step) {
    outgoing.value = from
    side.value = step
  }
  animation = rail.value.animate(
    [{ transform: translate(offset.value) }, { transform: translate(-step * stride) }],
    {
      duration: step ? 245 : 210,
      easing: step ? 'cubic-bezier(.2,.8,.25,1)' : 'cubic-bezier(.2,.9,.3,1.12)',
      fill: 'forwards',
    },
  )
  animation.onfinish = reset
}

// Transport buttons, system controls and automatic advance all change the
// track here. A swipe already sliding from the same track owns the animation.
watch(current, (next, previous) => {
  if (next.id === previous.id || previous.id === outgoing.value?.id) return
  if (!next.id || !previous.id || origin || !canAnimate()) return reset()
  reset()
  slide(props.player.queueStep || 1, previous)
})
watch(() => props.active, reset)

function pan(gesture) {
  if (!props.active || gesture.evt.target?.closest?.('.q-slider, .volume, .timeline')) return
  const { player } = props
  if (gesture.isFirst && stage.value) {
    reset()
    origin = current.value.id
    width = stage.value.clientWidth
  }
  if (!origin || origin !== current.value.id) return
  if (player.isLoading) return reset()

  const step = swipeStep(gesture)
  const available = canSwipe(player, step)
  if (!gesture.isFinal) {
    if (!width || !canAnimate()) return
    const target = available ? step : 0
    if (side.value !== target) {
      side.value = target
      emit('preview', target)
    }
    const distance = gesture.distance.x / width
    // Resist pulling past either end without giving the impression of a skip.
    offset.value = -step * (available ? Math.min(distance, 1) * 100 : 12 * Math.tanh(distance * 2))
    return
  }
  origin = null
  if (props.compact && step) ignoreClickUntil = performance.now() + 350
  // A receiver may decline the command. Wait for its actual track change.
  slide(available && !player.remote ? step : 0, current.value)
  if (available) emit('skip', step)
}

function afterSwipe(event) {
  if (event.detail === 0 || performance.now() >= ignoreClickUntil) return
  event.preventDefault()
  event.stopPropagation()
}

// Quasar can deliver a final pan while tearing down its directive.
onBeforeUnmount(reset)
</script>

<style scoped>
.track-slide {
  touch-action: pan-y;
  user-select: none;
}
.cover-stage {
  min-width: 0;
  overflow: hidden;
}
.cover-rail,
.cover {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
}
.cover {
  grid-area: 1 / 1;
  min-width: 0;
}
.track-slide:not(.compact) .cover-stage {
  border-radius: 12px;
  box-shadow: 0 20px 58px rgba(0, 0, 0, 0.33);
  pointer-events: none;
}
.art {
  display: grid;
  place-items: center;
  aspect-ratio: 1;
  min-width: 0;
  overflow: hidden;
  border-radius: 12px;
  color: #aab9cd;
  background: linear-gradient(135deg, #223145, #111723);
}
.art img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.video img {
  object-fit: contain;
}
.compact .cover-stage {
  width: fit-content;
  max-width: 100%;
}
/* The incoming title must not change the swipe distance under the finger. */
.compact .cover[aria-hidden] {
  contain: inline-size;
}
.compact .cover {
  display: flex;
  gap: 12px;
  align-items: center;
}
.mini-cover {
  padding: 0;
  border: none;
  flex: 0 0 52px;
  border-radius: 6px;
  cursor: pointer;
}
.mini-cover:focus-visible {
  outline: 2px solid #78d5ff;
  outline-offset: -2px;
}
@media (max-width: 699px) {
  .mini-cover {
    flex-basis: 44px;
  }
  .compact .cover {
    gap: 10px;
  }
}
</style>
