<template>
  <EntryList
    remote
    :title="t('adminInvites.title')"
    :rows="rows"
    :loading="loading"
    :error="error ? t('adminInvites.errorLoad') : ''"
    :empty-label="t('adminInvites.empty')"
    :no-results="t('searchResultsPage.noResults')"
    :sort-fields="sortFields"
    :sort-label="t('invite.sort')"
    initial-sort="created_at"
    :add-label="t('adminInvites.createInvite')"
    :disable-add="saving || deleting || error"
    @add="editInvite(null)"
    @query="search"
  >
    <template #default="{ row }">
      <InvitationCard
        admin
        :row="row"
        @edit="editInvite(row.invite)"
        @remove="confirmDelete(row)"
      />
    </template>
    <template #more>
      <PageEndTrigger v-if="more && !loading && !error" @load="load(true)" />
      <q-linear-progress v-if="loading && rows.length" class="q-mt-sm" indeterminate />
    </template>
    <template #dialogs>
      <ConfirmDeleteDialog
        v-model="showDeleteDialog"
        :message="t('adminInvites.deleteConfirm')"
        :loading="deleting"
        @confirm="performDelete"
      >
        <q-card-section class="q-pt-none text-grey-5 text-break">{{
          itemToDelete?.reference
        }}</q-card-section>
      </ConfirmDeleteDialog>
      <q-dialog v-model="showAddDialog" persistent>
        <q-card dark style="width: 460px; max-width: 94vw">
          <q-card-section>
            <div class="text-h6">
              {{
                selectedInvite ? $t('adminInvites.editInvite') : $t('adminInvites.createNewInvite')
              }}
            </div>
          </q-card-section>

          <q-card-section class="q-pt-none">
            <q-form id="invite-limits" @submit="saveInvite" class="q-gutter-y-md">
              <q-input
                outlined
                dark
                dense
                v-model="inviteForm.description"
                :label="$t('adminInvites.description')"
                :hint="$t('adminInvites.descriptionHint')"
              />

              <q-input
                outlined
                dark
                dense
                v-model="inviteForm.expires_at"
                :label="$t('adminInvites.expiresAt')"
                type="datetime-local"
                :max="selectedInvite ? localExpiry(selectedInvite?.expires_at) : undefined"
                :hint="$t('adminInvites.expiresAtHint')"
              />

              <q-input
                outlined
                dark
                dense
                v-model.number="inviteForm.max_uses"
                :label="$t('adminInvites.maxUses')"
                type="number"
                :min="Math.max(1, selectedInvite?.current_uses || 0)"
                max="100"
                step="1"
                required
                :hint="$t('adminInvites.maxUsesHint')"
              />

              <q-toggle
                v-if="selectedInvite"
                v-model="inviteForm.is_active"
                :label="$t('adminInvites.active')"
              />
            </q-form>
          </q-card-section>

          <q-card-actions align="right" class="text-primary">
            <q-btn
              flat
              :label="$t('adminInvites.cancel')"
              @click="showAddDialog = false"
              :disable="saving"
            />
            <q-btn
              unelevated
              no-caps
              color="primary"
              :label="$t('adminInvites.save')"
              type="submit"
              form="invite-limits"
              :loading="saving"
            />
          </q-card-actions>
        </q-card>
      </q-dialog>
    </template>
  </EntryList>
</template>
<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { date, useQuasar } from 'quasar'
import { updateInvite } from 'src/features/admin/access/accessAdminService'
import { getInvites, createInvite, deleteInvite } from 'src/features/account/social/socialService'
import { useListDelete } from 'src/shared/composables/useResourceList'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import { useInvitationRows } from 'src/features/account/social/useInvitationRows'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import InvitationCard from 'src/features/account/social/InvitationCard.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'

const { t } = useI18n()
const $q = useQuasar()
const saving = ref(false)
const showAddDialog = ref(false)
const selectedInvite = ref(null)
const inviteForm = ref({})
const sortFields = [
  { key: 'created_at', label: 'invite.createdAt' },
  { key: 'expires_at', label: 'invite.expiresAt' },
  { key: 'description', label: 'adminInvites.description' },
  { key: 'current_uses', label: 'invite.uses' },
]

const {
  rows: data,
  loading,
  more,
  error,
  load,
  refresh,
  search,
} = usePagedRows(
  (query, page, size, signal) =>
    getInvites({ ...query, page, size, include_expired: true }, signal),
  { enabled: () => !showAddDialog.value && !showDeleteDialog.value },
)
const rows = useInvitationRows(data)
const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (row) => deleteInvite(row.guid),
  errorContext: 'invites',
  refresh,
  onError: () => $q.notify({ type: 'negative', message: t('adminInvites.errorDelete') }),
})

const localExpiry = (value) => (value ? date.formatDate(value, 'YYYY-MM-DDTHH:mm') : '')
function editInvite(invite) {
  selectedInvite.value = invite
  inviteForm.value = {
    description: invite?.description || '',
    expires_at: localExpiry(invite?.expires_at),
    max_uses: invite?.max_uses ?? 1,
    is_active: invite?.is_active ?? true,
  }
  showAddDialog.value = true
}
async function saveInvite() {
  if (saving.value) return
  saving.value = true
  const editing = selectedInvite.value
  try {
    const { description, max_uses, expires_at, is_active } = inviteForm.value
    const payload = { description: description.trim() || null, max_uses }
    if (expires_at && expires_at !== localExpiry(editing?.expires_at))
      payload.expires_at = new Date(expires_at).toISOString()
    if (editing) await updateInvite(editing.guid, { ...payload, is_active })
    else await createInvite(payload)
    showAddDialog.value = false
    await refresh()
  } catch (err) {
    const detail = err?.response?.data?.detail
    $q.notify({
      type: 'negative',
      message:
        typeof detail === 'string'
          ? detail
          : t(editing ? 'adminInvites.errorUpdate' : 'adminInvites.errorCreate'),
    })
  } finally {
    saving.value = false
  }
}
</script>
