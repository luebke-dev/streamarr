<template>
  <q-select
    dense
    dark
    outlined
    :behavior="$q.screen.lt.sm || $q.screen.height < 500 ? 'dialog' : 'default'"
    :model-value="modelValue || (inherited ? 'inherit' : 'bundled')"
    :options="inherited ? ['inherit', ...versions] : versions"
    :option-label="label"
    :display-value="label(modelValue || inherited || 'bundled')"
    :label="t('runner.STREAMARR_WINE_VERSION')"
    :hint="
      inherited
        ? modelValue
          ? t('runner.default') + ' · ' + label(inherited)
          : t('runner.wineInherited')
        : undefined
    "
    @update:model-value="emit('update:modelValue', $event === 'inherit' ? null : $event)"
  />
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import { wineName } from './runnerSettings'

defineProps({ modelValue: String, inherited: String, versions: { type: Array, required: true } })
const emit = defineEmits(['update:modelValue'])
const { t } = useI18n()
function label(version) {
  if (version === 'inherit') return t('runner.wineInherit')
  return version === 'bundled' ? t('runner.wineBundled') : wineName(version)
}
</script>
