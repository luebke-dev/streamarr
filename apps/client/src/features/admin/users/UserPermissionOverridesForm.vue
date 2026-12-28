<template>
  <AdminPanel icon="mdi-shield-account-outline" :title="t('editUser.permissionOverrides')">
    <div class="access-body">
      <q-banner v-if="error" class="text-warning" role="alert">{{
        t('adminSettings.errors.loadFailed')
      }}</q-banner>
      <q-skeleton v-else-if="reading || !permOverrides" height="96px" />
      <q-form v-else @submit="savePermissionOverrides" class="access-stack">
        <p class="access-note">{{ t('editUser.permissionOverridesHint') }}</p>
        <PermissionFields
          v-model="permOverrides"
          scope="user"
          :busy="permLoading"
          :administrator="administrator"
          :restricted-launchers="groupRestrictsLaunchers"
          :server-limits="serverLimits"
          :server-age="serverAge"
        />
        <div class="access-actions">
          <q-btn
            flat
            no-caps
            :label="t('editUser.resetPermissions')"
            :disable="permLoading"
            @click="confirmReset"
          />
          <q-btn
            no-caps
            unelevated
            type="submit"
            color="primary"
            icon="mdi-check"
            :label="t('editUser.savePermissions')"
            :loading="permLoading"
          />
        </div>
      </q-form>
    </div>
  </AdminPanel>
</template>
<script setup>
import { ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import {
  getUserPermissionOverrides,
  updateUserPermissionOverrides,
} from 'src/features/admin/access/accessAdminService'
import { editableOverrides, permissionDefaults } from 'src/features/admin/access/userEditOptions'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import PermissionFields from 'src/features/admin/access/PermissionFields.vue'

const props = defineProps({
  userGuid: { type: String, required: true },
  administrator: Boolean,
  groupRestrictsLaunchers: Boolean,
  serverAge: Number,
  serverLimits: { type: Array, default: () => [] },
})
const emit = defineEmits(['saved'])
const { t } = useI18n()
const q = useQuasar()
const permLoading = ref(false)
let original = {}
const {
  data: permOverrides,
  loading: reading,
  error,
  refresh,
} = useAsyncResource(
  async () => {
    const guid = props.userGuid
    const values = editableOverrides(await getUserPermissionOverrides(guid))
    if (guid === props.userGuid) original = JSON.parse(JSON.stringify(values))
    return values
  },
  { immediate: true, watch: () => props.userGuid },
)
usePageRefresh(refresh, 15000, { enabled: () => !!error.value && !reading.value })

async function persist(values) {
  if (!permOverrides.value || error.value || reading.value || permLoading.value) return
  const guid = props.userGuid
  permLoading.value = true
  try {
    const saved = await updateUserPermissionOverrides(guid, values)
    if (guid !== props.userGuid) return
    const next = saved ? editableOverrides(saved) : { ...permOverrides.value, ...values }
    permOverrides.value = next
    original = JSON.parse(JSON.stringify(next))
    q.notify({ type: 'positive', message: t('editUser.permissionsSaved') })
    emit('saved')
  } catch {
    q.notify({ type: 'negative', message: t('editUser.permissionsSaveError') })
  } finally {
    permLoading.value = false
  }
}
function savePermissionOverrides() {
  if (!permOverrides.value) return
  const changes = editableOverrides(permOverrides.value, original)
  if (Object.keys(changes).length) return persist(changes)
}
function resetPermissionOverrides() {
  const values = permissionDefaults(true)
  // Resetting library controls must never accidentally unlock remote login.
  delete values.remote_access_enabled
  delete values.access_schedules
  return persist(values)
}
function confirmReset() {
  const guid = props.userGuid
  q.dialog({
    title: t('editUser.resetPermissions'),
    message: t('editUser.resetConfirm'),
    cancel: t('common.cancel'),
    ok: t('editUser.resetPermissions'),
  }).onOk(() => {
    if (guid === props.userGuid) void resetPermissionOverrides()
  })
}
</script>
