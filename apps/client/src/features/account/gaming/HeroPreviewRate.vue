<template>
  <q-select
    :model-value="modelValue"
    :label="t('settings.gameHeroRate')"
    :hint="t('settings.gameHeroRateHint')"
    :options="options"
    dense
    outlined
    map-options
    emit-value
    @update:model-value="$emit('update:modelValue', $event)"
  />
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { heroRates } from 'src/features/gaming/sessions/gamePreferences'

defineProps({ modelValue: Number })
defineEmits(['update:modelValue'])
const { t } = useI18n()
const options = computed(() => [
  { value: 0, label: t('playPage.automatic') },
  ...heroRates.map((value) => ({ value, label: value + ' FPS' })),
])
</script>
