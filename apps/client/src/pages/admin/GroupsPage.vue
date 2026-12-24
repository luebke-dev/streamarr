<template>
  <AdminAccessDirectory groups :add-label="t('adminGroups.createGroup')" :sort-fields="sortFields">
    <template #caption="{ row }">
      <q-item-label v-if="row.description" caption lines="2">{{ row.description }}</q-item-label>
    </template>
    <template #default="{ row }">
      <div class="group-totals"><AdminServiceMetrics :items="metrics(row)" /></div>
    </template>
  </AdminAccessDirectory>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import AdminAccessDirectory from 'src/components/admin/AdminAccessDirectory.vue'
import AdminServiceMetrics from 'src/components/admin/AdminServiceMetrics.vue'
const { t } = useI18n()
const sortFields = [
  { key: 'name', label: 'adminGroups.name' },
  { key: 'member_count', label: 'adminGroups.members' },
  { key: 'is_active', label: 'adminGroups.status' },
]
function metrics(row) {
  return [
    { key: 'members', label: t('adminGroups.members'), value: row.member_count },
    { key: 'libraries', label: t('adminGroups.libraries'), value: row.allowed_libraries.length },
    { key: 'streams', label: t('adminGroups.streams'), value: row.max_concurrent_streams },
    { key: 'games', label: t('adminGroups.games'), value: row.max_game_streams },
    {
      key: 'transcodes',
      label: t('adminGroups.transcodes'),
      value: row.max_concurrent_transcodings,
    },
  ]
}
</script>
<style scoped lang="scss">
.group-totals {
  padding: 0 var(--inset) 14px;
  @container services (max-width: 325px) {
    :deep(dt) {
      min-height: 3em;
    }
  }
  @container services (min-width: 510px) {
    :deep(.service-metrics) {
      grid-template-columns: repeat(5, minmax(0, 1fr));
    }
  }
}
</style>
