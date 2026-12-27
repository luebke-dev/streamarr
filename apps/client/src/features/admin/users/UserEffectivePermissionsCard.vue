<template>
  <AdminPanel icon="mdi-shield-check-outline" :title="t('editUser.effectivePermissions')">
    <div class="access-body">
      <q-banner v-if="error" class="text-warning" role="alert">{{
        t('editUser.accessLoadError')
      }}</q-banner>
      <q-skeleton v-else-if="!effective" height="96px" />
      <div v-else :aria-busy="loading">
        <p class="access-note">{{ t('editUser.effectivePermissionsHint') }}</p>
        <dl>
          <div class="wide">
            <dt>{{ t('adminGroups.allowedLibraries') }}</dt>
            <dd>{{ libraries || t('editUser.noLibraries') }}</dd>
          </div>
          <div>
            <dt>{{ t('editUser.librarySource') }}</dt>
            <dd>{{ t('editUser.sources.' + effective.source) }}</dd>
          </div>
          <div v-if="effective.group_names?.length">
            <dt>{{ t('editUser.groups') }}</dt>
            <dd>{{ effective.group_names.join(', ') }}</dd>
          </div>
          <div>
            <dt>{{ t('mcp.title') }}</dt>
            <dd>{{ t(effective.mcp_enabled ? 'mcp.on' : 'mcp.off') }}</dd>
          </div>
          <div v-for="[key, label] in STREAM_LIMITS" :key="key">
            <dt>{{ t('adminGroups.' + label) }}</dt>
            <dd>{{ effective[key] }}</dd>
          </div>
          <div>
            <dt>{{ t('launchers.title') }}</dt>
            <dd>
              {{ t(effective.game_launchers_enabled ? 'common.enabled' : 'common.disabled') }}
            </dd>
          </div>
          <div v-for="quality in qualities" :key="quality.key">
            <dt>{{ quality.label }}</dt>
            <dd>
              {{ quality.options.find((o) => o.value === effective[quality.key])?.label ?? '–' }}
            </dd>
          </div>
        </dl>
      </div>
    </div>
  </AdminPanel>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { getUserEffectivePermissions } from 'src/features/admin/access/accessAdminService'
import {
  buildAudioQualityOptions,
  buildLibraryOptions,
  STREAM_LIMITS,
  VIDEO_QUALITY_OPTIONS,
} from 'src/features/admin/access/userEditOptions'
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
const libraries = computed(() => {
  const options = buildLibraryOptions(t)
  return effective.value?.allowed_libraries
    ?.map((key) => options.find((o) => o.value === key)?.label ?? key)
    .join(', ')
})
const qualities = computed(() => [
  {
    key: 'max_video_quality',
    label: t('adminGroups.maxVideoQuality'),
    options: VIDEO_QUALITY_OPTIONS,
  },
  {
    key: 'max_audio_quality',
    label: t('adminGroups.maxAudioQuality'),
    options: buildAudioQualityOptions(t),
  },
])
usePageRefresh(refresh, 60000, { enabled: () => !loading.value })
defineExpose({ refresh })
</script>
<style scoped>
dl {
  margin: 16px 0 0;
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 160px), 1fr));
}
.wide {
  grid-column: 1 / -1;
}
dt {
  font-size: 12px;
  color: #aab1bb;
}
dd {
  font-weight: 550;
  margin: 4px 0 0;
  line-height: 1.35;
}
</style>
