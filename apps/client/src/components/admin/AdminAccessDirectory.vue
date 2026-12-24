<template>
  <AdminServiceList
    remote
    class="directory"
    :title="t(prefix + '.title')"
    :add-label="addLabel"
    :error="error ? t(prefix + '.loadError') : ''"
    :empty-label="t(prefix + '.empty')"
    :no-results="t(prefix + '.noResults')"
    :rows="rows"
    :loading="loading"
    :sort-fields="sortFields"
    :sort-label="t(prefix + '.sort')"
    :initial-sort="sortFields[0].key"
    @add="router.push(path + '/create')"
    @query="search"
  >
    <template #default="{ row }">
      <AdminServiceCard
        :label="nameFor(row)"
        :to="destination(row)"
        :host="row.email || row.description"
        :removable="groups || auth.user?.guid !== row.guid"
        icon="mdi-account-group-outline"
        @edit="router.push(editPath(row))"
        @remove="confirmDelete(row)"
      >
        <template v-if="!groups" #avatar>
          <router-link :to="destination(row)" tabindex="-1" aria-hidden="true" class="avatar-link">
            <UserAvatar :user="row" size="38px" />
          </router-link>
        </template>
        <template #badge>
          <q-icon
            v-if="row.is_active"
            name="mdi-check-circle"
            size="16px"
            color="positive"
            role="img"
            :aria-label="t('common.active')"
            :title="t('common.active')"
          />
          <span v-else class="inactive">{{ t('common.inactive') }}</span>
        </template>
        <template #caption><slot name="caption" :row="row" /></template>
        <slot :row="row" />
      </AdminServiceCard>
    </template>
    <template #more>
      <PageEndTrigger v-if="more && !loading && !error" @load="load(true)" />
      <q-linear-progress v-if="loading && rows.length" class="q-mt-sm" indeterminate />
    </template>
    <template #dialogs>
      <ConfirmDeleteDialog
        v-model="showDeleteDialog"
        :message="itemToDelete ? t(prefix + '.deleteConfirm', { name: nameFor(itemToDelete) }) : ''"
        :loading="deleting"
        @confirm="performDelete"
      />
    </template>
  </AdminServiceList>
</template>
<script setup>
import { ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useAuthStore } from 'src/stores/auth'
import { useAdminDelete } from 'src/composables/useAdminCrudList'
import { useAdminRefresh } from 'src/composables/useAdminRefresh'
import { getUsers, getGroups, deleteUser, deleteGroup } from 'src/services/accessAdminService'
import { getDisplayName } from 'src/utils/userDisplay'
import AdminServiceList from './AdminServiceList.vue'
import AdminServiceCard from './AdminServiceCard.vue'
import UserAvatar from 'src/components/UserAvatar.vue'
import ConfirmDeleteDialog from 'src/components/ConfirmDeleteDialog.vue'
import PageEndTrigger from 'src/components/PageEndTrigger.vue'

const props = defineProps({
  groups: Boolean,
  addLabel: { type: String, required: true },
  sortFields: { type: Array, required: true },
})
const { t } = useI18n()
const router = useRouter()
const auth = useAuthStore()
const q = useQuasar()
const prefix = props.groups ? 'adminGroups' : 'adminUsers'
const path = props.groups ? '/admin/groups' : '/admin/users'
const nameFor = props.groups ? (row) => row.name : getDisplayName
const editPath = (row) => path + '/' + row.guid + '/edit'
const destination = props.groups ? editPath : (row) => path + '/' + row.guid

const pageSize = 24
const rows = ref([])
const loading = ref(false)
const more = ref(false)
const error = ref(false)
let query = {
  order_by: props.sortFields[0].key,
  order_desc: props.sortFields[0].key === 'created_at',
}
let pages = 0
let pending
function stop() {
  pending?.abort()
  pending = null
  loading.value = false
}
function search(next) {
  stop()
  query = next
  rows.value = []
  pages = 0
  more.value = false
  error.value = false
  void load()
}

async function load(append = false) {
  if (!visible() || loading.value || (append && !more.value)) return
  const request = new AbortController()
  pending = request
  loading.value = true
  const data = new Map(append ? rows.value.map((row) => [row.guid, row]) : [])
  // A background refresh must preserve the loaded range and viewport. Only
  // request pages that the administrator has reached.
  const end = append ? pages + 1 : Math.max(1, pages)
  try {
    for (let page = append ? pages + 1 : 1; page <= end; page++) {
      const result = props.groups
        ? await getGroups(
            { ...query, include_inactive: true, skip: (page - 1) * pageSize, limit: pageSize },
            request.signal,
          )
        : await getUsers({ ...query, page, per_page: pageSize }, request.signal)
      if (request.signal.aborted) return
      for (const row of result) data.set(row.guid, row)
      if (result.length === pageSize && page < end) continue
      rows.value = [...data.values()]
      pages = page
      more.value = result.length === pageSize
      error.value = false
      break
    }
  } catch {
    if (!request.signal.aborted) error.value = true
  } finally {
    if (pending === request) {
      loading.value = false
      pending = null
    }
  }
}

const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useAdminDelete({
  deleteItem: (row) => (props.groups ? deleteGroup : deleteUser)(row.guid),
  errorContext: prefix,
  refresh() {
    stop()
    return load()
  },
  onError: () => q.notify({ type: 'negative', message: t(prefix + '.deleteError') }),
})
const { visible } = useAdminRefresh(load, 60000, {
  immediate: true,
  enabled: () => !showDeleteDialog.value && !loading.value,
  pause: stop,
})
</script>
<style scoped lang="scss">
.avatar-link {
  display: inline-flex;
  border-radius: 50%;
  text-decoration: none;
}
.inactive {
  flex: none;
  padding: 2px 6px;
  color: #c1c5cb;
  background: #ffffff10;
  border-radius: 6px;
  font-size: 11px;
}
.directory :deep(.clients) {
  gap: 10px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 410px), 1fr));
}
</style>
