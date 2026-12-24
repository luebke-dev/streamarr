<template>
  <q-expansion-item
    icon="mdi-video"
    :label="t('broadcastInputs.title')"
    @hide="stop"
    @show="refresh"
  >
    <div class="q-pa-md">
      <p>
        {{ t('broadcastInputs.localHint') }}
      </p>
      <div
        v-for="kind in ['facecam', 'mic']"
        :key="kind"
        class="row items-center q-gutter-sm q-mb-sm"
      >
        <q-select
          class="col"
          outlined
          dense
          emit-value
          map-options
          :label="t('twitch.' + kind)"
          :options="choices(kind)"
          :model-value="selected[kind] || ''"
          @update:model-value="choose(kind, $event)"
        />
        <q-btn
          no-caps
          :icon="active === kind ? 'mdi-stop' : 'mdi-play'"
          :label="active === kind ? t('twitch.end') : t('broadcastInputs.test')"
          @click="test(kind)"
        />
      </div>
      <video
        v-show="active === 'facecam'"
        ref="video"
        autoplay
        playsinline
        style="max-width: 100%; width: 320px"
      />
      <q-linear-progress
        v-if="active === 'mic'"
        size="10px"
        :value="level"
        :aria-label="t('broadcastInputs.level')"
      />
      <p v-if="error" role="alert">{{ t(error.key, error.args) }}</p>
    </div>
  </q-expansion-item>
</template>
<script setup>
import { useMediaCapture, stopCapture } from 'src/platform/mediaCapture'
import { onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  broadcastConstraints,
  broadcastInputs,
  playFacecam,
  selectBroadcastInput,
} from 'src/features/gaming/broadcast/broadcastInputs'
const { t } = useI18n()
const devices = ref([]),
  selected = ref(broadcastInputs()),
  active = ref(''),
  level = ref(0),
  video = ref(null),
  error = ref(null)
let stream,
  audio,
  frame,
  timer,
  generation = 0
function choices(kind) {
  const items = devices.value.filter(
    (d) => d.kind === (kind === 'mic' ? 'audioinput' : 'videoinput') && d.deviceId,
  )
  const options = items.map((d, i) => ({
    label: d.label || t('twitch.' + kind) + ' ' + (i + 1),
    value: d.deviceId,
  }))
  if (selected.value[kind] && !options.some((o) => o.value === selected.value[kind]))
    options.push({
      label: t('broadcastInputs.unavailable'),
      value: selected.value[kind],
      disable: true,
    })
  return [{ label: t('broadcastInputs.systemDefault'), value: '' }, ...options]
}
async function refresh() {
  try {
    devices.value = await navigator.mediaDevices.enumerateDevices()
    if (error.value?.key === 'broadcastInputs.accessDenied') error.value = null
  } catch {
    error.value = { key: 'broadcastInputs.accessDenied' }
  }
}
function stop() {
  generation++
  clearTimeout(timer)
  cancelAnimationFrame(frame)
  stopCapture(stream)
  if (video.value) video.value.srcObject = null
  void audio?.close()
  stream = audio = null
  level.value = 0
  active.value = ''
}
function choose(kind, id) {
  stop()
  selectBroadcastInput(kind, id)
  selected.value = broadcastInputs()
}
async function test(kind) {
  const previous = active.value
  stop()
  if (previous === kind) return
  const id = generation
  active.value = kind
  error.value = null
  try {
    const local = await capture(broadcastConstraints(kind))
    if (generation !== id) {
      stopCapture(local)
      return
    }
    stream = local
    timer = setTimeout(stop, 30000)
    local.getTracks().forEach(
      (track) =>
        (track.onended = () => {
          if (id === generation) stop()
        }),
    )
    void refresh()
    if (kind === 'facecam') {
      await playFacecam(video.value, local)
    } else {
      audio = new AudioContext()
      const analyser = audio.createAnalyser()
      audio.createMediaStreamSource(local).connect(analyser)
      const samples = new Float32Array(analyser.fftSize)
      await audio.resume()
      function meter() {
        if (id !== generation) return
        analyser.getFloatTimeDomainData(samples)
        level.value = Math.min(
          1,
          Math.sqrt(samples.reduce((s, v) => s + v * v, 0) / samples.length) * 5,
        )
        frame = requestAnimationFrame(meter)
      }
      meter()
    }
  } catch (cause) {
    if (generation !== id) return
    stop()
    error.value = cause?.name
      ? { key: 'broadcastInputs.accessHint', args: { reason: cause.name } }
      : { key: 'broadcastInputs.accessDenied' }
  }
}
const capture = useMediaCapture(stop)
navigator.mediaDevices?.addEventListener?.('devicechange', refresh)
onBeforeUnmount(() => navigator.mediaDevices?.removeEventListener?.('devicechange', refresh))
</script>
