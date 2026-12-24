<template>
  <q-select
    v-model="listGuid"
    :label="$t('pageLayouts.list')"
    :options="listOptions"
    emit-value
    map-options
    outlined
    dense
    clearable
  />
  <q-input
    v-model="updateSource"
    :label="labels.listUpdateSource"
    outlined
    dense
    clearable
    :hint="labels.listUpdateSourceHint"
  />
</template>
<script setup>
defineProps({
  labels: { type: Object, required: true },
  listOptions: { type: Array, required: true },
})
const listGuid = defineModel('listGuid')
const updateSource = defineModel('updateSource')
</script>
