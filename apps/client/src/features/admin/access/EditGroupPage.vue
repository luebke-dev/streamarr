<template>
  <q-page class="admin-config admin-access">
    <q-banner v-if="error" class="text-warning" role="alert">{{
      t('adminGroups.loadError')
    }}</q-banner>
    <q-skeleton v-else-if="loading || !formData" height="150px" />
    <q-form v-else :key="groupId" class="access-stack" @submit="saveGroup">
      <AdminPanel icon="mdi-account-group-outline" :title="t('adminGroups.basicInfo')">
        <div class="access-body access-stack">
          <q-input
            v-model.trim="formData.name"
            :label="t('adminGroups.name')"
            maxlength="100"
            outlined
            dense
            hide-bottom-space
            :rules="[(value) => !!value?.trim() || t('adminGroups.nameRequired')]"
            :disable="saving"
          />
          <q-input
            v-model="formData.description"
            :label="t('adminGroups.description')"
            type="textarea"
            autogrow
            outlined
            dense
            :disable="saving"
          />
          <q-toggle
            v-model="formData.is_active"
            :label="t('adminGroups.isActive')"
            :disable="saving"
          />
        </div>
      </AdminPanel>
      <AdminPanel icon="mdi-shield-account-outline" :title="t('adminGroups.permissions')">
        <div class="access-body">
          <p v-if="limitError" class="text-warning" role="alert">{{ t('access.limitsFailed') }}</p>
          <PermissionFields
            v-model="formData"
            scope="group"
            :busy="saving"
            :server-age="limits?.parental_max_age"
            :server-limits="blocked"
            :restricted-launchers="
              !!limits?.parental_max_age ||
              limits?.parental_max_age === 0 ||
              !!limits?.library_rules?.games?.only_allowed ||
              !!limits?.library_rules?.games?.block?.length
            "
          />
        </div>
      </AdminPanel>
      <div class="access-actions">
        <q-btn flat no-caps :label="t('common.cancel')" to="/admin/groups" :disable="saving" />
        <q-btn
          unelevated
          no-caps
          icon="mdi-check"
          :label="t(groupId ? 'common.save' : 'adminGroups.createGroup')"
          color="primary"
          type="submit"
          :loading="saving"
        />
      </div>
    </q-form>
  </q-page>
</template>
<script setup>
import { ref, computed } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { getGroup, createGroup, updateGroup } from 'src/features/admin/access/accessAdminService'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import {
  groupFields,
  REQUEST_RIGHTS,
  PARTY_RIGHTS,
} from 'src/features/admin/access/userEditOptions'
import { getPermissionDefaults } from 'src/features/admin/system/systemAdminService'
import PermissionFields from 'src/features/admin/access/PermissionFields.vue'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'

const router = useRouter()
const route = useRoute()
const { t } = useI18n()
const q = useQuasar()
const groupId = computed(() => route.params.id)
const saving = ref(false)
const { data: limits, error: limitError } = useAsyncResource(getPermissionDefaults, {
  immediate: true,
})
const blocked = computed(() =>
  [...REQUEST_RIGHTS, ...PARTY_RIGHTS, 'remote_access_enabled', 'game_launchers_enabled'].filter(
    (key) => limits.value?.[key] === false,
  ),
)
const {
  data: formData,
  loading,
  error,
  refresh,
} = useAsyncResource(
  async () => groupFields(groupId.value ? await getGroup(groupId.value) : undefined),
  { immediate: true, watch: groupId },
)
usePageRefresh(refresh, 15000, { enabled: () => !!error.value && !loading.value })

async function saveGroup() {
  if (!formData.value || loading.value || saving.value || error.value) return
  const id = groupId.value
  saving.value = true
  try {
    const payload = groupFields(formData.value)
    if (id) await updateGroup(id, payload)
    else await createGroup(payload)
    if (id === groupId.value) await router.push('/admin/groups')
  } catch {
    q.notify({
      type: 'negative',
      message: t(id ? 'adminGroups.updateError' : 'adminGroups.createError'),
    })
  } finally {
    saving.value = false
  }
}
</script>
