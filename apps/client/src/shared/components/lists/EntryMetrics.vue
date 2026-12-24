<template>
  <dl class="service-metrics">
    <div v-for="field in items" :key="field.key" :class="{ 'has-errors': field.warning }">
      <dt>{{ field.label }}</dt>
      <dd :title="field.hint" :aria-label="field.hint">{{ field.value }}</dd>
    </div>
  </dl>
</template>
<script setup>
defineProps({ items: { type: Array, required: true } })
</script>
<style scoped lang="scss">
.service-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  padding: 12px;
  margin: 0;
  gap: 10px 8px;
  border-radius: 12px;
  background: #ffffff08;
  dt {
    font-size: 12px;
    color: #a7acb6;
    overflow-wrap: anywhere;
  }
  dd {
    font-size: 17px;
    font-weight: 600;
    line-height: 1.35;
    margin: 2px 0 0;
    font-variant-numeric: tabular-nums;
  }
  .has-errors dd {
    color: #ffa69e;
  }
}
@container services (min-width: 700px) {
  .service-metrics {
    grid-template-columns: repeat(auto-fit, minmax(78px, 1fr));
    padding: 12px 16px;
  }
}
</style>
