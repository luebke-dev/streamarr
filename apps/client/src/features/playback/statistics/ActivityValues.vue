<template>
  <ul class="breakdown" :aria-label="label">
    <li v-for="part in parts" :key="part.key">
      <i :style="{ backgroundColor: libraryColor(part.key) }" />
      {{ t('statistics.media.' + part.key) }}
      <strong>{{ measure === 'seconds' ? usageTime(part.value, locale) : part.value }}</strong>
    </li>
  </ul>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import { libraryColor } from 'src/shared/utils/libraryColors'
import { usageTime } from './report'

defineProps({ parts: Array, measure: String, label: String })
const { t, locale } = useI18n()
</script>

<style scoped>
.breakdown {
  display: flex;
  align-content: flex-start;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 13px;
  min-height: 41px;
  margin: 0;
  padding: 0;
  list-style: none;
  color: var(--dim);
  font-size: 12px;
}
li {
  display: flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}
i {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  box-shadow: inset 0 0 0 1px #ffffff38;
}
strong {
  color: white;
  font-variant-numeric: tabular-nums;
}
</style>
