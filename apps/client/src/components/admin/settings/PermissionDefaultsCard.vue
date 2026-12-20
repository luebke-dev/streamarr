<template>
  <SettingsForm
    ref="form"
    :load="getPermissionDefaults"
    :save="save"
    :label="t('adminSettings.permissions.save')"
    v-slot="{ values, saving }"
  >
    <div class="fields">
      <q-select
        class="full"
        v-model="values.allowed_libraries"
        :options="libraries"
        :label="t('adminGroups.allowedLibraries')"
        multiple
        use-chips
        emit-value
        map-options
        outlined
        dense
        :disable="saving"
      />
    </div>
    <div>
      <h3>{{ t('adminGroups.streamingLimits') }}</h3>
      <div class="fields three">
        <q-input
          v-for="[key, label] in limits"
          :key="key"
          v-model.number="values[key]"
          :label="t('adminGroups.' + label)"
          outlined
          dense
          type="number"
          min="0"
          step="1"
          :disable="saving"
          hide-bottom-space
          :rules="[validLimit]"
        />
      </div>
    </div>
    <div>
      <h3>{{ t('adminGroups.qualityLimits') }}</h3>
      <div class="fields">
        <q-select
          v-model="values.max_video_quality"
          :options="VIDEO_QUALITY_OPTIONS"
          :label="t('adminGroups.maxVideoQuality')"
          outlined
          dense
          emit-value
          map-options
          :disable="saving"
        />
        <q-select
          v-model="values.max_audio_quality"
          :options="audioQualityOptions"
          :label="t('adminGroups.maxAudioQuality')"
          outlined
          dense
          emit-value
          map-options
          :disable="saving"
        />
      </div>
    </div>
  </SettingsForm>
</template>
<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getPermissionDefaults, savePermissionDefaults } from 'src/services/systemAdminService'
import {
  LIBRARY_OPTIONS,
  VIDEO_QUALITY_OPTIONS,
  buildAudioQualityOptions,
} from 'src/utils/userEditOptions'
import SettingsForm from './SettingsForm.vue'

const { t } = useI18n()
const form = ref(null)
const limits = [
  ['max_concurrent_streams', 'maxConcurrentStreams'],
  ['max_game_streams', 'maxGameStreams'],
  ['max_concurrent_transcodings', 'maxConcurrentTranscodings'],
]
const libraries = computed(() =>
  LIBRARY_OPTIONS.map((value) => ({ value, label: t(value === 'series' ? 'shows' : value) })),
)
const audioQualityOptions = computed(() => buildAudioQualityOptions(t))
const validLimit = (value) =>
  (Number.isInteger(value) && value >= 0) || t('adminSettings.permissions.invalidLimit')
function save(values) {
  const keys = [
    'allowed_libraries',
    'max_video_quality',
    'max_audio_quality',
    ...limits.map(([key]) => key),
  ]
  return savePermissionDefaults(Object.fromEntries(keys.map((key) => [key, values[key]])))
}
defineExpose({ reload: () => form.value?.reload() })
</script>
