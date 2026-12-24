<template>
  <ServiceList
    personal
    :title="t('invite.title')"
    :rows="rows"
    :page-size="20"
    :loading="loading"
    :error="error ? t('invite.loadError') : ''"
    :empty-label="t('invite.noInvites')"
    :no-results="t('searchResultsPage.noResults')"
    :sort-fields="sortFields"
    :sort-label="t('invite.sort')"
    :add-label="t('invite.createButton')"
    :adding="creating"
    :disable-add="creating || deleting || !!error"
    @add="createLink"
  >
    <template #default="{ row }">
      <InvitationCard :row="row" @remove="confirmDelete(row)" />
    </template>
    <template #dialogs>
      <ConfirmDeleteDialog
        v-model="showDeleteDialog"
        :message="t('invite.deleteConfirm')"
        :loading="deleting"
        @confirm="performDelete"
      >
        <q-card-section class="q-pt-none text-grey-5 text-break">{{
          itemToDelete?.reference
        }}</q-card-section>
      </ConfirmDeleteDialog>
    </template>
  </ServiceList>
</template>

<script setup>
import { ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import ServiceList from 'src/shared/components/lists/EntryList.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import { useListDelete } from 'src/shared/composables/useResourceList'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { useInviteLink } from 'src/features/account/social/useInviteLink'
import { useInvitationRows } from 'src/features/account/social/useInvitationRows'
import {
  getAllInvites,
  createInvite,
  deleteInvite,
} from 'src/features/account/social/socialService'
import InvitationCard from 'src/features/account/social/InvitationCard.vue'

const { t } = useI18n()
const $q = useQuasar()
const copyInviteLink = useInviteLink()
const creating = ref(false)
const { data, loading, error, refresh } = useAsyncResource(getAllInvites, {
  initial: [],
  immediate: true,
})
const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (row) => deleteInvite(row.guid),
  errorContext: 'invites',
  refresh,
  onError: () => $q.notify({ type: 'negative', message: t('invite.deleteError') }),
})
const sortFields = [
  { key: 'created_at', label: 'invite.createdAt' },
  { key: 'expires_at', label: 'invite.expiresAt' },
  { key: 'status', label: 'invite.statusLabel' },
  { key: 'recipient', label: 'invite.usedBy' },
]

const rows = useInvitationRows(data)

async function createLink() {
  if (creating.value) return
  creating.value = true
  try {
    const invite = await createInvite()
    await copyInviteLink(invite, 'invite.createdAndCopied')
    await refresh()
  } catch {
    $q.notify({ type: 'negative', message: t('invite.createError') })
  } finally {
    creating.value = false
  }
}

usePageRefresh(refresh, 60000, {
  enabled: () => !creating.value && !showDeleteDialog.value && !loading.value,
})
</script>
