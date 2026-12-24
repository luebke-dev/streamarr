<template>
  <div class="rate-pair">
    <q-input
      :model-value="limit"
      :label="limitLabel"
      outlined
      dense
      type="number"
      min="0"
      step="1"
      clearable
      :disable="busy"
      @update:model-value="(v) => $emit('update:limit', v === null || v === '' ? null : Number(v))"
    />
    <q-select
      :model-value="period"
      :options="periodOptions"
      :label="periodLabel"
      :aria-label="limitLabel + ' · ' + periodLabel"
      outlined
      dense
      emit-value
      map-options
      :clearable="individual"
      :disable="busy"
      @update:model-value="(v) => $emit('update:period', v)"
    />
  </div>
</template>
<script setup>
defineProps({
  limit: { type: Number, default: null },
  period: { type: Number, default: null },
  limitLabel: { type: String, required: true },
  periodLabel: { type: String, required: true },
  periodOptions: { type: Array, required: true },
  individual: Boolean,
  busy: Boolean,
})
defineEmits(['update:limit', 'update:period'])
</script>
<style scoped>
.rate-pair {
  display: grid;
  min-width: 0;
  gap: 10px;
  grid-template-columns: minmax(0, 1fr) minmax(152px, 40%);
}
@container permissions (max-width: 410px) {
  .rate-pair {
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
    padding-bottom: 12px;
    border-bottom: 1px solid #ffffff12;
  }
  .rate-pair:last-child {
    padding-bottom: 0;
    border: 0;
  }
}
</style>
