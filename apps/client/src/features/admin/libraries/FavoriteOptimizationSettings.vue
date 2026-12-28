<template>
  <section class="settings-panel">
    <div class="panel-header">
      <h2 class="col">
        <q-icon class="admin-glyph" name="mdi-content-save-cog-outline" size="22px" />
        {{ label('title') }}
      </h2>
      <q-toggle
        dense
        :disable="busy"
        :model-value="policy.enabled"
        :aria-label="label('title')"
        @update:model-value="patch({ enabled: $event })"
      />
    </div>
    <p class="form-note">{{ label('about') }}</p>
    <div v-if="policy.enabled" class="option-grid q-mt-md">
      <q-select
        outlined
        dense
        emit-value
        map-options
        options-dense
        :disable="busy"
        :model-value="policy.video_codec"
        :label="label('codec')"
        :options="codecs"
        @update:model-value="changeCodec"
      />
      <q-select
        outlined
        dense
        emit-value
        map-options
        options-dense
        :disable="busy"
        :model-value="policy.max_resolution"
        :label="label('resolution')"
        :options="resolutions"
        @update:model-value="patch({ max_resolution: $event })"
      />
      <q-input
        v-if="transcode"
        outlined
        dense
        hide-bottom-space
        :disable="busy"
        type="number"
        suffix="%"
        min="1"
        max="90"
        step="1"
        :label="label('savings')"
        :model-value="policy.minimum_savings"
        :rules="[(value) => valid(value, 90)]"
        @update:model-value="patch({ minimum_savings: Number($event) || null })"
      />
      <q-input
        outlined
        dense
        hide-bottom-space
        :disable="busy"
        type="number"
        min="1"
        max="365"
        step="1"
        :label="label('days')"
        :model-value="policy.restore_days"
        :rules="[(value) => valid(value, 365)]"
        @update:model-value="patch({ restore_days: Number($event) || null })"
      />
    </div>
    <div v-if="policy.enabled && transcode" class="form-note q-mt-md">
      {{ label('thresholdHint') }}
    </div>
    <div v-if="policy.enabled && policy.video_codec !== 'keep'" class="switch-list q-mt-md">
      <q-toggle
        dense
        left-label
        :disable="busy"
        :model-value="policy.upgrade_optimized"
        :aria-label="label('upgrade')"
        @update:model-value="patch({ upgrade_optimized: $event })"
      >
        <span class="switch-copy">
          <strong>{{ label('upgrade') }}</strong>
          <span>{{ label('upgradeHint') }}</span>
        </span>
      </q-toggle>
    </div>
  </section>

  <section v-if="policy.enabled" class="settings-panel">
    <div class="panel-header">
      <h2>
        <q-icon class="admin-glyph" name="mdi-subtitles-outline" size="22px" />
        {{ label('tracks') }}
      </h2>
    </div>
    <div class="option-grid">
      <q-select
        outlined
        dense
        emit-value
        map-options
        multiple
        use-chips
        options-dense
        stack-label
        :disable="busy"
        :label="label('audio')"
        :options="LIBRARY_LANGUAGES"
        :model-value="policy.audio_languages"
        :display-value="policy.audio_languages.length ? undefined : label('keepAll')"
        @update:model-value="patch({ audio_languages: $event || [] })"
      />
      <q-select
        outlined
        dense
        emit-value
        map-options
        options-dense
        :disable="busy"
        :model-value="policy.subtitle_mode"
        :label="label('subtitles')"
        :options="subtitleModes"
        @update:model-value="patch({ subtitle_mode: $event })"
      />
      <q-select
        v-if="policy.subtitle_mode === 'languages'"
        outlined
        dense
        hide-bottom-space
        emit-value
        map-options
        multiple
        use-chips
        options-dense
        :disable="busy"
        :options="LIBRARY_LANGUAGES"
        :label="label('subtitleLanguages')"
        :rules="[(values) => values.length > 0 || label('selectLanguage')]"
        :model-value="policy.subtitle_languages"
        @update:model-value="patch({ subtitle_languages: $event || [] })"
      />
    </div>
    <p class="form-note q-mt-md">{{ label('tracksHint') }}</p>
    <p
      v-if="policy.subtitle_mode !== 'all'"
      :class="policy.subtitle_mode === 'none' ? 'text-warning' : 'form-note'"
      role="status"
    >
      {{ label(policy.subtitle_mode === 'none' ? 'subtitleWarning' : 'subtitleHint') }}
    </p>
  </section>
  <p v-if="policy.enabled" class="form-note">{{ label('restoreHint') }}</p>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { LIBRARY_LANGUAGES } from 'src/shared/utils/mediaLanguages'

defineProps({ busy: Boolean })
const policy = defineModel({ type: Object, required: true })
const { t } = useI18n()
const label = (key) => t('adminLibrary.optimization.' + key)
const codecs = computed(() => [
  { value: 'keep', label: label('original') },
  { value: 'hevc', label: 'HEVC (H.265)' },
  { value: 'av1', label: 'AV1' },
  { value: 'h264', label: 'H.264' },
])
const resolutions = computed(() => [
  { value: 'original', label: label('original') },
  { value: '4k', label: '4K UHD' },
  { value: '1080p', label: '1080p' },
  { value: '720p', label: '720p' },
])
const subtitleModes = computed(() => [
  { value: 'all', label: label('keepAll') },
  { value: 'languages', label: label('byLanguage') },
  { value: 'none', label: label('removeAll') },
])
const transcode = computed(
  () => policy.value.video_codec !== 'keep' || policy.value.max_resolution !== 'original',
)
function patch(updates) {
  policy.value = { ...policy.value, ...updates }
}
function changeCodec(video_codec) {
  patch({
    video_codec,
    upgrade_optimized: video_codec !== 'keep' && policy.value.upgrade_optimized,
  })
}
function valid(value, max) {
  return (
    (Number.isInteger(Number(value)) && value >= 1 && value <= max) ||
    t('adminLibrary.optimization.range', { max })
  )
}
</script>

<style scoped>
.option-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
  gap: 16px;
  align-items: start;
}
.option-grid > * {
  min-width: 0;
}
</style>
