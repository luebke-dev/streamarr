<template>
  <AdminPanel icon="mdi-shield-check-outline" :title="t('editUser.effectivePermissions')">
    <div class="access-body">
      <q-banner v-if="error" class="text-warning" role="alert">{{
        t('editUser.accessLoadError')
      }}</q-banner>
      <q-skeleton v-else-if="!effective" height="96px" />
      <div v-else :aria-busy="loading">
        <p class="access-note">{{ t('editUser.effectivePermissionsHint') }}</p>
        <LibraryAccessSummary :effective="effective" />
      </div>
    </div>
  </AdminPanel>
</template>
<script setup>
import { computed } from 'vue'
import LibraryAccessSummary from 'src/features/account/LibraryAccessSummary.vue'
import { useI18n } from 'vue-i18n'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { getUserEffectivePermissions } from 'src/features/admin/access/accessAdminService'
const props = defineProps({ userGuid: { type: String, required: true } })
const { t } = useI18n()
const {
  data: effective,
  loading,
  error,
  refresh,
} = useAsyncResource(() => getUserEffectivePermissions(props.userGuid), {
  immediate: true,
  watch: () => props.userGuid,
})
usePageRefresh(refresh, 60000, { enabled: () => !loading.value })
const groupRestrictsLaunchers = computed(() => {
  const values = effective.value
  return Boolean(
    values?.age_sources?.some((source) => source.group || source.server) ||
    values?.library_controls?.games?.sources?.some(
      (source) => (source.group || source.server) && (source.only_allowed || source.block_count),
    ),
  )
})
const serverLimits = computed(() => effective.value?.server_limits || [])
const serverAge = computed(() => effective.value?.age_sources?.find((row) => row.server)?.age)
defineExpose({ refresh, groupRestrictsLaunchers, serverLimits, serverAge })
</script>
