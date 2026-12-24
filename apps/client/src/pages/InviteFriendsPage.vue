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
      <ServiceCard :label="row.label" icon="mdi-link-variant">
        <template #caption>
          <q-item-label caption class="invite-status" :class="row.color">
            {{ row.available || !row.recipient ? row.status : row.status + ' · ' + row.recipient }}
          </q-item-label>
        </template>
        <template #actions>
          <q-item-section side>
            <div class="row no-wrap">
              <q-btn
                v-if="row.available"
                round
                flat
                icon="mdi-content-copy"
                :aria-label="t('invite.copyLink') + ' · ' + row.reference"
                @click="copyInviteLink(row.invite)"
              >
                <q-tooltip>{{ t('invite.copyLink') }}</q-tooltip>
              </q-btn>
              <q-btn
                round
                flat
                icon="mdi-trash-can-outline"
                color="red-4"
                :aria-label="t('invite.delete') + ' · ' + row.reference"
                @click="confirmDelete(row)"
              >
                <q-tooltip>{{ t('invite.delete') }}</q-tooltip>
              </q-btn>
            </div>
          </q-item-section>
        </template>
        <ServiceMetrics class="invitation-info" :items="row.metrics" />
      </ServiceCard>
    </template>
    <template #dialogs>
      <ConfirmDeleteDialog
        v-model="showDeleteDialog"
        :message="t('invite.deleteConfirm')"
        :loading="deleting"
        @confirm="performDelete"
      >
        <q-card-section class="q-pt-none text-grey-5 invite-status">{{
          itemToDelete?.reference
        }}</q-card-section>
      </ConfirmDeleteDialog>
    </template>
  </ServiceList>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import ServiceList from 'src/components/admin/AdminServiceList.vue'
import ServiceCard from 'src/components/admin/AdminServiceCard.vue'
import ServiceMetrics from 'src/components/admin/AdminServiceMetrics.vue'
import ConfirmDeleteDialog from 'src/components/ConfirmDeleteDialog.vue'
import { useAdminDelete } from 'src/composables/useAdminCrudList'
import { useAdminRefresh } from 'src/composables/useAdminRefresh'
import { useAsyncResource } from 'src/composables/useAsyncResource'
import { useInviteLink } from 'src/composables/useInviteLink'
import { settingsDateFormatter } from 'src/composables/useMediaFormatters'
import { getAllInvites, createInvite, deleteInvite } from 'src/services/socialService'
import { getDisplayName } from 'src/utils/userDisplay'

const { t, locale } = useI18n()
const $q = useQuasar()
const copyInviteLink = useInviteLink()
const formatDate = settingsDateFormatter({ locale, t })
const shortDate = computed(
  () => new Intl.DateTimeFormat(locale.value, { dateStyle: 'short', timeStyle: 'short' }),
)
const creating = ref(false)
const { data, loading, error, refresh } = useAsyncResource(getAllInvites, {
  initial: [],
  immediate: true,
})
const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useAdminDelete({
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

function statusOf(invite) {
  if (invite.is_used || invite.current_uses >= invite.max_uses) return 'accepted'
  if (!invite.is_active) return 'inactive'
  if (Date.parse(invite.expires_at) <= Date.now()) return 'expired'
  return 'pending'
}

function dateMetric(key, value) {
  return {
    key,
    label: t('invite.' + key),
    value: shortDate.value.format(new Date(value)),
    hint: formatDate(value),
  }
}

function describe(invite) {
  const state = statusOf(invite)
  const status = t('invite.status.' + state)
  const recipient = invite.used_by ? getDisplayName(invite.used_by) : ''
  const label = invite.description || t('invite.link')
  const reference = label + ' · ' + formatDate(invite.created_at)
  return {
    invite,
    guid: invite.guid,
    label,
    reference,
    status,
    recipient,
    available: state === 'pending',
    color: {
      accepted: 'text-positive',
      pending: 'text-blue-3',
      expired: 'text-red-4',
      inactive: 'text-grey-5',
    }[state],
    searchTerms: [status, recipient, reference, formatDate(invite.expires_at)].join(' '),
    created_at: Date.parse(invite.created_at),
    expires_at: Date.parse(invite.expires_at),
    metrics: [
      dateMetric('createdAt', invite.created_at),
      dateMetric('expiresAt', invite.expires_at),
      {
        key: 'uses',
        label: t('invite.uses'),
        value: invite.current_uses + ' / ' + invite.max_uses,
      },
    ],
  }
}

const rows = computed(() => data.value.map(describe))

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

useAdminRefresh(refresh, 60000, {
  enabled: () => !creating.value && !showDeleteDialog.value && !loading.value,
})
</script>
<style scoped lang="scss">
.invite-status {
  overflow-wrap: anywhere;
}
.invitation-info {
  margin: 0 var(--inset) var(--inset);
  :deep(dd) {
    font-size: clamp(12px, 3.8cqi, 15px);
    overflow-wrap: anywhere;
  }
}
</style>
