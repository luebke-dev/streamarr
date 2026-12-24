<template>
  <EntryList
    remote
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
      <EntryCard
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
      </EntryCard>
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
  </EntryList>
</template>
<script setup>
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useAuthStore } from 'src/shared/session/auth'
import { useListDelete } from 'src/shared/composables/useResourceList'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import { getGroups } from 'src/shared/api/groups'
import { getUsers, deleteGroup } from 'src/features/admin/access/accessAdminService'
import { deleteUser } from 'src/shared/session/userApi'
import { getDisplayName } from 'src/shared/utils/userDisplay'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import UserAvatar from 'src/shared/components/UserAvatar.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'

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

const { rows, loading, more, error, search, load, refresh } = usePagedRows(
  async (query, page, pageSize, signal) => {
    const items = props.groups
      ? await getGroups(
          { ...query, include_inactive: true, skip: (page - 1) * pageSize, limit: pageSize },
          signal,
        )
      : await getUsers({ ...query, page, per_page: pageSize }, signal)
    return { items }
  },
  { initialSort: props.sortFields[0].key, enabled: () => !showDeleteDialog.value },
)

const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (row) => (props.groups ? deleteGroup : deleteUser)(row.guid),
  errorContext: prefix,
  refresh,
  onError: () => q.notify({ type: 'negative', message: t(prefix + '.deleteError') }),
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
</style>
