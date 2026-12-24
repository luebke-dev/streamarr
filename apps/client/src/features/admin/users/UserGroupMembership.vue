<template>
  <q-expansion-item
    v-model="open"
    class="admin-card memberships"
    icon="mdi-account-group-outline"
    :label="t('adminGroups.manage')"
    :caption="t('adminGroups.manageHint')"
    @before-show="refresh"
  >
    <div class="q-pa-md q-pt-sm">
      <q-banner v-if="error" role="alert" class="text-warning">{{
        t('adminGroups.loadError')
      }}</q-banner>
      <q-skeleton v-else-if="loading || !groups" height="96px" />
      <p v-else-if="!groups.length" class="access-note">{{ t('adminGroups.emptyActive') }}</p>
      <template v-else>
        <q-input
          v-if="groups.length > 5 || filter"
          v-model="filter"
          clearable
          outlined
          dense
          :label="t('common.search')"
        />
        <p v-if="!filteredRows.length" class="access-note q-pt-sm">
          {{ t('adminGroups.noResults') }}
        </p>
        <q-list separator>
          <q-item v-for="group in filteredRows" :key="group.guid" class="q-px-none">
            <q-item-section>
              <q-item-label>{{ group.name }}</q-item-label>
              <q-item-label v-if="group.description" lines="2" caption>{{
                group.description
              }}</q-item-label>
            </q-item-section>
            <q-item-section side>
              <q-btn
                flat
                round
                :color="group.member ? 'positive' : 'primary'"
                :icon="group.member ? 'mdi-account-check-outline' : 'mdi-account-plus-outline'"
                :aria-label="action(group) + ' · ' + group.name"
                :loading="busy === group.guid"
                :disable="!!busy"
                @click="confirm(group)"
              >
                <q-tooltip>{{ action(group) }}</q-tooltip>
              </q-btn>
            </q-item-section>
          </q-item>
        </q-list>
      </template>
    </div>
  </q-expansion-item>
</template>
<script setup>
import { ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useRowFilter } from 'src/shared/composables/useResourceList'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { getActiveGroups } from 'src/shared/api/groups'
import { getUserGroupIds, setGroupMembership } from 'src/features/admin/access/accessAdminService'
import { getDisplayName } from 'src/shared/utils/userDisplay'

const props = defineProps({ user: { type: Object, required: true } })
const emit = defineEmits(['saved'])
const { t } = useI18n()
const q = useQuasar()
const open = ref(false)
const busy = ref(null)
const {
  data: groups,
  loading,
  error,
  refresh,
} = useAsyncResource(async () => {
  const [active, ids] = await Promise.all([getActiveGroups(), getUserGroupIds(props.user.guid)])
  const current = new Set(ids)
  return active.map((group) => ({ ...group, member: current.has(group.guid) }))
})
const { filter, filteredRows } = useRowFilter(groups)
usePageRefresh(refresh, 15000, {
  enabled: () => open.value && !!error.value && !loading.value && !busy.value,
})
const action = (group) => t(group.member ? 'adminGroups.remove' : 'adminGroups.grant')
function confirm(group) {
  if (busy.value) return
  const user = props.user
  q.dialog({
    title: t('adminGroups.manage'),
    message: t(group.member ? 'adminGroups.removeConfirm' : 'adminGroups.grantConfirm', {
      user: getDisplayName(user),
      group: group.name,
    }),
    cancel: t('common.cancel'),
    ok: action(group),
  }).onOk(async () => {
    if (user.guid !== props.user.guid || busy.value) return
    busy.value = group.guid
    try {
      await setGroupMembership(user.guid, group.guid, !group.member)
      emit('saved')
    } catch {
      q.notify({ type: 'negative', message: t('adminGroups.membershipsFailed') })
    } finally {
      busy.value = null
      await refresh()
    }
  })
}
</script>
<style scoped>
.memberships {
  overflow-wrap: anywhere;
}
</style>
