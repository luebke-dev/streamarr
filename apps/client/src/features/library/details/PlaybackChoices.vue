<template>
  <div v-if="seconds || audio.length || choices" class="playback-choices">
    <span v-if="seconds">{{
      t('player.endsAt', { time: formatEndTime(seconds, locale, now) })
    }}</span>
    <span v-if="audio.length && !choices"
      ><q-icon name="mdi-volume-high" /> {{ audio[audioIndex]?.label }}</span
    >
    <q-btn
      v-if="choices"
      flat
      dense
      no-caps
      class="track-picker"
      icon-right="mdi-chevron-down"
      :aria-label="t('settings.playback')"
    >
      <span v-if="files.length > 1">{{
        file?.quality || (file?.height ? file.height + 'p' : t('settings.versionChoice'))
      }}</span>
      <span v-if="audio.length"
        ><q-icon name="mdi-volume-high" /> {{ audio[audioIndex]?.label }}</span
      >
      <span v-if="subs.length"
        ><q-icon name="mdi-subtitles-outline" />
        {{ subs[subIndex]?.label || t('settings.automaticTrack') }}</span
      >
      <q-menu class="q-pa-md" style="width: min(330px, 90vw)">
        <q-select
          v-if="files.length > 1"
          v-model="source"
          :label="t('settings.versionChoice')"
          :options="versions"
          map-options
          emit-value
        />
        <q-select
          v-if="audio.length > 1"
          v-model="audioIndex"
          :label="t('player.audioTrack')"
          :options="audio"
          map-options
          emit-value
        />
        <q-select
          v-if="subs.length"
          v-model="subIndex"
          :label="t('player.subtitles')"
          :options="[{ value: -1, label: t('settings.automaticTrack') }, ...subs]"
          map-options
          emit-value
        />
      </q-menu>
    </q-btn>
  </div>
</template>
<script setup>
import { computed, ref, watch, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { formatEndTime } from 'src/shared/composables/useMediaFormatters'
import { getMediaLanguageLabel } from 'src/shared/utils/mediaLanguages'
const props = defineProps({
  files: { type: Array, required: true },
  runtime: Number,
  userData: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['change'])
const { t, locale } = useI18n()
const auth = useAuthStore()
const now = ref(Date.now())
const clock = setInterval(() => {
  now.value = Date.now()
}, 30000)
onUnmounted(() => clearInterval(clock))
const source = ref(0),
  audioIndex = ref(0),
  subIndex = ref(-1)
const file = computed(() => props.files[source.value])
const seconds = computed(() => {
  const duration =
    file.value?.duration || props.userData.duration_seconds || (props.runtime || 0) * 60
  const position = props.userData.playback_position_seconds || 0
  return position > 0 && position < duration && !props.userData.is_played
    ? duration - position
    : duration
})
const versions = computed(() =>
  props.files.map((f, value) => ({
    value,
    label: [value + 1, f.quality || (f.height && f.height + 'p'), f.codec || f.file_name]
      .filter(Boolean)
      .join(' · '),
  })),
)
const probe = computed(() => {
  try {
    if (file.value?.probe_data && typeof file.value.probe_data === 'object')
      return file.value.probe_data
    return JSON.parse(file.value?.probe_data || '{}') || {}
  } catch {
    return {}
  }
})
function language(code) {
  if (!code) return ''
  try {
    return new Intl.Locale(code).language
  } catch {
    return code
  }
}
function tracks(type) {
  const list = probe.value[type + '_streams']
  if (!Array.isArray(list)) return []
  // FFmpeg maps relative indices within each kind of stream.
  return list.map((track, value) => {
    const lang = language(track.language)
    return {
      value,
      lang,
      label:
        [
          getMediaLanguageLabel(lang),
          track.title,
          track.codec_name,
          track.channels && track.channels + ' ch',
        ]
          .filter(Boolean)
          .join(' · ') || '#' + (value + 1),
    }
  })
}
const audio = computed(() => tracks('audio'))
const subs = computed(() => tracks('subtitle'))
const choices = computed(
  () => props.files.length > 1 || audio.value.length > 1 || subs.value.length,
)
watch(
  audio,
  (list) => {
    const saved = props.userData.selected_audio_track_index
    audioIndex.value =
      source.value === 0 && list[saved]?.value != null
        ? saved
        : ((auth.audioLanguages || [])
            .map((lang) => list.find((t) => t.lang === language(lang)))
            .find(Boolean)?.value ??
          Math.max(0, probe.value.audio_streams?.findIndex?.((s) => s.default) ?? 0))
    subIndex.value = -1
  },
  { immediate: true, flush: 'sync' },
)
watch(
  [file, audioIndex, subIndex],
  () => {
    const query = {}
    if (file.value?.guid && choices.value) query.media_source_id = file.value.guid
    if (audio.value.length > 1) query.audio_stream_index = audioIndex.value
    if (subIndex.value >= 0) query.subtitle_stream_index = subIndex.value
    emit('change', query)
  },
  { immediate: true },
)
</script>
<style scoped>
.playback-choices {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 14px;
  color: #ddd;
  font-size: 0.88rem;
  margin-top: 6px;
}
.playback-choices span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}
.track-picker {
  max-width: 100%;
  font-size: 13px;
}
.track-picker :deep(.q-btn__content) {
  gap: 10px;
  flex-wrap: nowrap;
  min-width: 0;
}
.track-picker span {
  min-width: 0;
}
.track-picker span .q-icon {
  font-size: 17px;
}
@media (max-width: 768px) {
  .playback-choices {
    gap: 2px 8px;
  }
  .track-picker {
    min-height: 42px;
  }
}
</style>
