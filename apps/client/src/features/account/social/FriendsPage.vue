<template>
  <ServiceList
    personal
    :title="t('friends.title')"
    :rows="rows"
    :page-size="20"
    :loading="loading"
    :error="error ? t('friends.loadError') : ''"
    :empty-label="t('friends.noFriends')"
    :no-results="t('searchResultsPage.noResults')"
    :sort-fields="sortFields"
    :sort-label="t('friends.sort')"
    :add-label="t('friends.addFriend')"
    :disable-add="busy || !!error"
    @add="openRequest"
  >
    <template #default="{ row }">
      <ServiceCard :label="row.label">
        <template #avatar>
          <UserAvatar :user="row.person" size="38px" />
        </template>
        <template #caption>
          <q-item-label v-if="row.label !== row.person.email" caption class="email">
            {{ row.person.email }}
          </q-item-label>
          <q-item-label v-if="row.kind !== 'friend'" caption class="request-state">
            <q-icon
              :name="row.incoming ? 'mdi-arrow-bottom-left' : 'mdi-arrow-top-right'"
              size="16px"
            />
            {{ row.status }}
          </q-item-label>
        </template>
        <template #actions>
          <q-item-section side>
            <div class="row no-wrap">
              <q-btn
                v-if="row.incoming"
                round
                flat
                icon="mdi-check"
                color="positive"
                :aria-label="t('common.accept') + ' · ' + row.label"
                :loading="accepting === row.guid"
                :disable="busy"
                @click="accept(row)"
              >
                <q-tooltip>{{ t('common.accept') }}</q-tooltip>
              </q-btn>
              <q-btn
                round
                flat
                :icon="row.kind === 'friend' ? 'mdi-account-minus-outline' : 'mdi-close'"
                :color="row.incoming ? 'red-4' : undefined"
                :aria-label="row.action + ' · ' + row.label"
                :disable="busy"
                @click="confirmDelete(row)"
              >
                <q-tooltip>{{ row.action }}</q-tooltip>
              </q-btn>
            </div>
          </q-item-section>
        </template>
      </ServiceCard>
    </template>
    <template #dialogs>
      <q-dialog v-model="adding" :persistent="sending" aria-labelledby="add-friend">
        <q-card flat dark bordered class="admin-card friend-form">
          <q-form novalidate @submit="sendRequest">
            <q-card-section class="row items-center">
              <q-icon name="mdi-account-plus-outline" size="24px" class="q-mr-sm" />
              <div id="add-friend" class="text-h6">{{ t('friends.addFriend') }}</div>
            </q-card-section>
            <q-card-section class="q-pt-none">
              <q-input
                v-model="email"
                type="email"
                outlined
                hide-bottom-space
                autofocus
                autocomplete="email"
                :label="t('friends.emailLabel')"
                :error="!!emailError"
                :error-message="emailError"
                :disable="sending"
                @update:model-value="emailError = ''"
              />
            </q-card-section>
            <q-card-actions align="right" class="q-px-md q-pb-md">
              <q-btn
                flat
                no-caps
                :label="t('common.cancel')"
                :disable="sending"
                @click="adding = false"
              />
              <q-btn
                color="primary"
                unelevated
                no-caps
                type="submit"
                :label="t('friends.sendRequest')"
                :loading="sending"
              />
            </q-card-actions>
          </q-form>
        </q-card>
      </q-dialog>
      <ConfirmDeleteDialog
        v-model="showDeleteDialog"
        :message="itemToDelete?.question || ''"
        :confirm-label="itemToDelete?.action"
        :loading="deleting"
        @confirm="performDelete"
      >
        <q-card-section v-if="itemToDelete" class="row items-center q-pt-none">
          <UserAvatar :user="itemToDelete.person" class="q-mr-sm" />
          <span class="col email">{{ itemToDelete.label }}</span>
        </q-card-section>
      </ConfirmDeleteDialog>
    </template>
  </ServiceList>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { isValidEmail } from 'src/shared/utils/email'
import ServiceList from 'src/shared/components/lists/EntryList.vue'
import ServiceCard from 'src/shared/components/lists/EntryCard.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import UserAvatar from 'src/shared/components/UserAvatar.vue'
import { useListDelete } from 'src/shared/composables/useResourceList'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import {
  getFriends,
  getPendingFriendRequests,
  getSentFriendRequests,
  sendFriendRequest,
  acceptFriendRequest,
  rejectFriendRequest,
  deleteFriendship,
} from 'src/features/account/social/socialService'
import { useAuthStore } from 'src/shared/session/auth'
import { getDisplayName } from 'src/shared/utils/userDisplay'

const { t } = useI18n()
const $q = useQuasar()
const auth = useAuthStore()
const adding = ref(false)
const sending = ref(false)
const email = ref('')
const emailError = ref('')
const accepting = ref(null)
const sortFields = [
  { key: 'label', label: 'common.name' },
  { key: 'status', label: 'invite.statusLabel' },
]
const actions = {
  incoming: ['friends.incoming', 'common.decline', 'friends.rejectConfirm'],
  outgoing: ['friends.outgoing', 'common.withdraw', 'friends.withdrawConfirm'],
  friend: ['friends.title', 'common.remove', 'friends.removeConfirm'],
}

const { data, loading, error, refresh } = useAsyncResource(
  () => Promise.all([getPendingFriendRequests(), getSentFriendRequests(), getFriends()]),
  { initial: [[], [], []], immediate: true },
)
const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (row) => (row.incoming ? rejectFriendRequest(row.guid) : deleteFriendship(row.guid)),
  errorContext: 'friends',
  refresh,
  onError: notifyError,
})
const busy = computed(() => !!accepting.value || deleting.value || sending.value)

function describe(entry, kind) {
  const person = entry.requester.guid === auth.user?.guid ? entry.addressee : entry.requester
  const [status, action, question] = actions[kind]
  return {
    guid: entry.guid,
    kind,
    incoming: kind === 'incoming',
    person,
    label: getDisplayName(person),
    status: t(status),
    action: t(action),
    question: t(question),
    searchTerms: person.email + ' ' + t(status),
  }
}

const rows = computed(() => {
  const [incoming, outgoing, friends] = data.value
  return [
    ...incoming.map((entry) => describe(entry, 'incoming')),
    ...outgoing.map((entry) => describe(entry, 'outgoing')),
    ...friends.map((entry) => describe(entry, 'friend')),
  ]
})

function notifyError() {
  $q.notify({ type: 'negative', message: t('common.actionFailed') })
}

function openRequest() {
  email.value = ''
  emailError.value = ''
  adding.value = true
}

function requestError(error) {
  const detail = String(error.response?.data?.detail || '').toLowerCase()
  const known = {
    'no user': 'no_user',
    yourself: 'self_request',
    'already friends': 'already_friends',
    'already pending': 'already_pending',
    'cannot send': 'blocked',
  }
  const match = Object.keys(known).find((phrase) => detail.includes(phrase))
  return match ? t('friends.errors.' + known[match]) : t('friends.requestSentError')
}

async function sendRequest() {
  if (busy.value) return
  const address = email.value.trim()
  if (!isValidEmail(address)) {
    emailError.value = t(address ? 'friends.emailInvalid' : 'friends.emailRequired')
    return
  }
  sending.value = true
  try {
    await sendFriendRequest(address)
    adding.value = false
    $q.notify({ type: 'positive', message: t('friends.requestSent') })
    await refresh()
  } catch (error) {
    emailError.value = requestError(error)
  } finally {
    sending.value = false
  }
}

async function accept(row) {
  if (busy.value) return
  accepting.value = row.guid
  try {
    await acceptFriendRequest(row.guid)
    await refresh()
  } catch {
    notifyError()
  } finally {
    accepting.value = null
  }
}

usePageRefresh(refresh, 30000, {
  enabled: () => !adding.value && !showDeleteDialog.value && !busy.value && !loading.value,
})
</script>
<style scoped>
.email {
  overflow-wrap: anywhere;
}
.request-state {
  color: var(--streamarr-primary-ink, #a3caff);
  display: flex;
  align-items: center;
  gap: 4px;
}
.friend-form {
  width: 440px;
  max-width: 92vw;
  border-radius: 15px;
}
</style>
