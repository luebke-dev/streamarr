<template>
  <SettingsForm
    ref="form"
    track-changes
    :load="getPermissionDefaults"
    :save="save"
    :label="t('adminSettings.permissions.save')"
    v-slot="{ values, saving }"
  >
    <p class="text-caption text-grey-5 q-mb-md">{{ t('access.serverHint') }}</p>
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
import { editableOverrides } from 'src/features/admin/access/userEditOptions'
import PermissionFields from 'src/features/admin/access/PermissionFields.vue'
import SettingsForm from './SettingsForm.vue'

const { t } = useI18n()
const form = ref(null)
function save(values, original) {
  return savePermissionDefaults(editableOverrides(values, original))
}
defineExpose({ reload: () => form.value?.reload() })
</script>
