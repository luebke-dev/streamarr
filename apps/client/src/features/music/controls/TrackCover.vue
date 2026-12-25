<template>
  <div ref="stage" v-track-swipe.horizontal.prevent="pan" class="cover-stage">
    <div ref="rail" class="cover-rail" :style="{ transform: translate(offset) }">
      <div
        v-for="(face, i) in faces"
        :key="firstKey + i"
        class="cover"
        :class="{ video }"
        :style="i ? { transform: translate(side * stride) } : null"
        :aria-hidden="i ? 'true' : undefined"
      >
        <img v-if="face.artwork" :src="face.artwork" :alt="i ? '' : face.label" draggable="false" />
        <q-icon v-else :name="placeholder" size="100px" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { TouchPan as vTrackSwipe } from 'quasar'
import { canSwipe, swipeStep } from './trackSwipe'

const props = defineProps({
  player: { type: Object, required: true },
  artwork: String,
  preview: String,
  label: String,
  placeholder: { type: String, required: true },
  video: Boolean,
})
const emit = defineEmits(['skip', 'preview'])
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

const trackIdentity = computed(() => {
  const { player } = props
  const track = player.currentTrack || player.requestedTrack
  // Receiver status is replaced on every tick, even within the same song.
  return player.remote ? track?.guid || track?.title : track
})

const faces = computed(() => {
  const current = { artwork: props.artwork, label: props.label }
  if (!side.value) return [current]
  const start = outgoing.value || current
  const incoming = current.artwork !== start.artwork ? current.artwork : null
  return [start, { artwork: incoming || props.preview }]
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

function pan(gesture) {
  const { player } = props
  if (gesture.isFirst && stage.value) {
    reset()
    origin = trackIdentity.value
    width = stage.value.clientWidth
  }
  if (!origin || origin !== trackIdentity.value || player.isLoading) {
    reset()
    return
  }

  const step = swipeStep(gesture)
  const available = canSwipe(player, step)
  const canAnimate = width && !motion?.matches && rail.value?.animate
  if (!gesture.isFinal) {
    if (!canAnimate) return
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
  if (available) {
    if (canAnimate) {
      outgoing.value = { artwork: props.artwork, label: props.label }
      side.value = step
    }
    emit('skip', step)
  }
  if (!canAnimate || (!available && !offset.value)) return reset()
  animation = rail.value.animate(
    [
      { transform: translate(offset.value) },
      { transform: translate(available ? -step * stride : 0) },
    ],
    {
      duration: available ? 245 : 210,
      easing: available ? 'cubic-bezier(.2,.8,.25,1)' : 'cubic-bezier(.2,.9,.3,1.12)',
      fill: 'forwards',
    },
  )
  animation.onfinish = reset
}

// Quasar can deliver a final pan while tearing down its directive.
onBeforeUnmount(reset)
</script>

<style scoped>
.cover-stage {
  aspect-ratio: 1;
  position: relative;
  touch-action: pan-y;
  user-select: none;
  overflow: hidden;
  border-radius: 12px;
  box-shadow: 0 20px 58px rgba(0, 0, 0, 0.33);
}
.cover-rail,
.cover {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
.cover {
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: 12px;
  color: #aab9cd;
  background: linear-gradient(135deg, #223145, #111723);
}
.cover img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.video img {
  object-fit: contain;
}
</style>
