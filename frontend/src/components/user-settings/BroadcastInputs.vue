<template>
  <q-expansion-item
    icon="mdi-video"
    :label="
      text('ContentCreatorr · Kamera und Mikrofon', 'ContentCreatorr · Camera and microphone')
    "
    @hide="stop"
    @show="refresh"
  >
    <div class="q-pa-md">
      <p>
        {{
          text(
            'Lokaler Test ohne Übertragung. Die Auswahl gilt beim nächsten Einschalten der Quelle.',
            'Local test only. Selection applies the next time you enable the source.',
          )
        }}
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
          :label="active === kind ? text('Stoppen', 'Stop') : text('Lokal testen', 'Test locally')"
          @click="test(kind)"
        />
      </div>
      <video
        v-show="active === 'facecam'"
        ref="video"
        muted
        autoplay
        playsinline
        style="max-width: 100%; width: 320px"
      />
      <q-linear-progress
        v-if="active === 'mic'"
        size="10px"
        :value="level"
        :aria-label="text('Mikrofonpegel', 'Microphone level')"
      />
      <p v-if="error" role="alert">{{ error }}</p>
    </div>
  </q-expansion-item>
</template>
<script setup>
import { onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  broadcastConstraints,
  broadcastInputs,
  selectBroadcastInput,
} from 'src/utils/broadcastInputs'
const { t, locale } = useI18n()
const text = (de, en) => (locale.value.startsWith('de') ? de : en)
const devices = ref([]),
  selected = ref(broadcastInputs()),
  active = ref(''),
  level = ref(0),
  video = ref(null),
  error = ref('')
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
      label: text('Gerät nicht verfügbar', 'Device unavailable'),
      value: selected.value[kind],
      disable: true,
    })
  return [{ label: text('Systemstandard', 'System default'), value: '' }, ...options]
}
async function refresh() {
  try {
    devices.value = await navigator.mediaDevices.enumerateDevices()
  } catch {
    error.value = text('Gerätezugriff nicht verfügbar', 'Device access unavailable')
  }
}
function stop() {
  generation++
  clearTimeout(timer)
  cancelAnimationFrame(frame)
  stream?.getTracks().forEach((track) => track.stop())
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
  error.value = ''
  try {
    const local = await navigator.mediaDevices.getUserMedia(broadcastConstraints(kind))
    if (generation !== id) {
      local.getTracks().forEach((t) => t.stop())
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
      video.value.srcObject = local
      await video.value.play()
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
  } catch (e) {
    if (generation !== id) return
    stop()
    error.value =
      text('Gerät prüfen oder Zugriff erlauben', 'Check device or allow access') +
      ' (' +
      e.name +
      ')'
  }
}
function hidden() {
  if (document.hidden) stop()
}
document.addEventListener('visibilitychange', hidden)
navigator.mediaDevices?.addEventListener?.('devicechange', refresh)
onBeforeUnmount(() => {
  stop()
  document.removeEventListener('visibilitychange', hidden)
  navigator.mediaDevices?.removeEventListener?.('devicechange', refresh)
})
</script>
