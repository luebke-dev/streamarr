<template>
  <SettingsForm
    ref="form"
    :load="getPermissionDefaults"
    :save="save"
    :label="t('adminSettings.permissions.save')"
    v-slot="{ values, saving }"
  >
    <PermissionFields :model-value="values" :busy="saving" scope="server" />
  </SettingsForm>
</template>
<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  getPermissionDefaults,
  savePermissionDefaults,
} from 'src/features/admin/system/systemAdminService'
import { STREAM_LIMITS } from 'src/features/admin/access/userEditOptions'
import PermissionFields from 'src/features/admin/access/PermissionFields.vue'
import SettingsForm from './SettingsForm.vue'

const { t } = useI18n()
const form = ref(null)
function save(values) {
  const keys = [
    'allowed_libraries',
    'mcp_enabled',
    'max_video_quality',
    'max_audio_quality',
    ...STREAM_LIMITS.map(([key]) => key),
  ]
  return savePermissionDefaults(Object.fromEntries(keys.map((key) => [key, values[key]])))
}
defineExpose({ reload: () => form.value?.reload() })
</script>
