<template>
  <q-card flat bordered>
    <q-card-section class="column q-gutter-y-md">
      <div class="row items-center q-gutter-x-sm">
        <q-icon name="mdi-music" size="sm" color="primary" />
        <div class="text-subtitle1 text-weight-medium">{{ t('audioPlayer.musicPlayback') }}</div>
      </div>
      <q-toggle
        :model-value="gapless"
        :label="t('audioPlayer.gapless')"
        :disable="busy"
        @update:model-value="change({ music_gapless: $event })"
      />
      <div v-if="gapless" class="q-px-sm">
        <div class="row items-center justify-between q-gutter-x-sm">
          <span>{{ t('audioPlayer.crossfade') }}</span>
          <strong>{{
            fade ? t('audioPlayer.seconds', { count: fade }) : t('audioPlayer.noFade')
          }}</strong>
        </div>
        <q-slider
          v-model="fade"
          :min="0"
          :max="12"
          snap
          markers
          :disable="busy"
          :aria-label="t('audioPlayer.crossfade')"
          @change="change({ music_crossfade_seconds: $event })"
        />
      </div>
      <q-select
        dense
        outlined
        emit-value
        map-options
        :label="t('audioPlayer.levels')"
        :options="modes"
        :disable="busy"
        :model-value="prefs.music_replaygain || 'off'"
        @update:model-value="change({ music_replaygain: $event })"
      />
      <q-toggle
        :model-value="prefs.music_autoplay === true"
        :label="t('audioPlayer.autoplay')"
        :disable="busy"
        @update:model-value="change({ music_autoplay: $event })"
      />
    </q-card-section>
  </q-card>
</template>

<script setup>
import { ref, watch, computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({ prefs: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['change'])
const { t } = useI18n()
const fade = ref(0)
const gapless = computed(() => props.prefs.music_gapless !== false)
const modes = computed(() =>
  ['off', 'track', 'album'].map((value) => ({
    label: t('audioPlayer.gain.' + value),
    value,
  })),
)
watch(
  () => [props.busy, props.prefs.music_crossfade_seconds],
  ([busy, seconds]) => {
    if (!busy) fade.value = seconds || 0
  },
  { immediate: true },
)
function change(patch) {
  emit('change', patch)
}
</script>
