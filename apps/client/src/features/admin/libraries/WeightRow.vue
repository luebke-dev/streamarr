<template>
  <div class="weight">
    <strong>{{ label }}</strong>
    <q-slider
      :model-value="Number(value) || 0"
      :min="0"
      :max="100"
      :step="1"
      :disable="busy"
      :aria-label="label"
      label
      color="primary"
      @update:model-value="value = $event"
    />
    <q-input
      v-model.number="value"
      :aria-label="label + ' · ' + t('qualityProfile.points')"
      :disable="busy"
      type="number"
      dense
      outlined
      min="0"
      max="100"
      step="1"
      hide-bottom-space
      :rules="[valid]"
    />
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n'

defineProps({ label: { type: String, required: true }, busy: Boolean })
const value = defineModel({ type: [Number, String], required: true })
const emit = defineEmits(['invalid'])
const { t } = useI18n()
function valid(input) {
  const n = Number(input)
  if (input !== '' && Number.isInteger(n) && n >= 0 && n <= 100) return true
  emit('invalid')
  return '0 – 100'
}
</script>

<style scoped>
.weight {
  display: grid;
  grid-template-columns: minmax(100px, 22%) minmax(0, 1fr) 88px;
  align-items: center;
  gap: 20px;
}
.weight strong {
  font-weight: 500;
  overflow-wrap: anywhere;
}
.weight :deep(.q-field__native) {
  text-align: center;
}
@container system-settings (max-width: 460px) {
  .weight {
    grid-template-columns: minmax(0, 1fr) 72px;
    gap: 4px 16px;
  }
  .weight strong {
    grid-column: 1 / -1;
  }
}
</style>
