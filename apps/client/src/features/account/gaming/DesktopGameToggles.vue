<template>
  <div class="desktop-switches q-mt-sm">
    <q-toggle
      v-for="[key, label] in fields"
      :key="key"
      :model-value="settings[key]"
      :label="t(label)"
      @update:model-value="$emit('update', key, $event)"
    />
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n'

defineProps({
  fields: { type: Array, required: true },
  settings: { type: Object, required: true },
})
defineEmits(['update'])
const { t } = useI18n()
</script>

<style scoped>
.desktop-switches {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(260px, 100%), 1fr));
  gap: 2px 16px;
}
</style>
