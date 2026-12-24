<template>
  <div v-for="field in fields" :key="field.key">
    <q-select
      :model-value="field.key === 'credits' ? creditsMode(prefs) : prefs.skip_intro_mode"
      :display-value="
        field.key === 'credits' && creditsMode(prefs) == null ? t('settings.skipMixed') : undefined
      "
      :label="t(field.labelKey)"
      :disable="busy"
      :options="options"
      emit-value
      map-options
      outlined
      dense
      @update:model-value="(mode) => change(field.key, mode)"
    >
      <template #prepend><q-icon :name="field.icon" size="19px" /></template>
    </q-select>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { creditsMode, withCreditsMode } from 'src/features/playback/markers/skipPreferences'
const props = defineProps({ prefs: { type: Object, required: true }, busy: Boolean })
const emit = defineEmits(['change'])
const { t } = useI18n()
const fields = [
  { key: 'skip_intro_mode', icon: 'mdi-skip-next', labelKey: 'settings.skipIntro' },
  { key: 'credits', icon: 'mdi-movie-open', labelKey: 'settings.skipCredits' },
]
const options = computed(() => [
  { value: 'button', label: t('settings.skipModeButton') },
  { value: 'auto', label: t('settings.skipModeAuto') },
  { value: 'disabled', label: t('settings.skipModeDisabled') },
])
function change(key, mode) {
  emit(
    'change',
    key === 'credits'
      ? withCreditsMode(props.prefs, mode)
      : { ...props.prefs, skip_intro_mode: mode },
  )
}
</script>
