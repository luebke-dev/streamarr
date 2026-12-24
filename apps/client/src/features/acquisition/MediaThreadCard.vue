<template>
  <EntryCard
    :label="row.title"
    :to="'/media/' + entry.media_item_guid"
    :icon="issue ? 'mdi-flag-outline' : 'mdi-inbox-arrow-down-outline'"
    :editable="false"
  >
    <template #badge>
      <q-badge rounded :class="['status', { open: open }]" :label="status(entry.status)" />
    </template>
    <template #caption>
      <q-item-label caption>
        {{
          [
            !personal && row.user,
            issue && t(issueReasons[entry.reason] || 'player.reportOther'),
            date(entry.updated_at),
          ]
            .filter(Boolean)
            .join(' · ')
        }}
      </q-item-label>
      <q-item-label v-if="watch" caption class="text-grey-4">
        {{ t(entry.status === 'matched' ? 'acquisition.onPlay' : 'acquisition.onMatch') }}
      </q-item-label>
      <q-item-label v-if="lastText && !expanded" class="ellipsis q-mt-xs text-grey-4">{{
        lastText
      }}</q-item-label>
      <q-item-label v-if="issue && open && entry.automation_state" caption class="text-grey-4">
        {{ t('acquisition.automationStates.' + entry.automation_state) }}
      </q-item-label>
    </template>
    <template #actions>
      <q-item-section side>
        <q-btn
          flat
          round
          :icon="expanded ? 'mdi-chevron-up' : 'mdi-chevron-down'"
          :aria-label="t('acquisition.history') + ' ' + row.title"
          :aria-expanded="expanded"
          @click="emit('toggle')"
        />
      </q-item-section>
    </template>
    <section v-if="expanded" class="conversation">
      <q-separator dark />
      <ol v-if="entry.thread?.length" class="q-pa-none">
        <li v-for="(note, index) in entry.thread" :key="index">
          <div class="text-caption text-grey-5">
            {{ [date(note.at), status(note.status)].filter(Boolean).join(' · ') }}
          </div>
          <div v-if="note.text" class="note">{{ note.text }}</div>
        </li>
      </ol>
      <div v-if="!personal && row.candidate" class="note q-my-md">
        <strong>{{ t('acquisition.alternative') }}</strong>
        <div>{{ row.candidate }}</div>
      </div>
      <div v-if="open">
        <q-input
          v-if="!watch"
          outlined
          dense
          dark
          autogrow
          maxlength="1500"
          v-model="text"
          :disable="busy"
          :label="t('acquisition.comment')"
        />
        <div class="actions">
          <q-btn
            v-for="action in actions"
            :key="action"
            no-caps
            :flat="action !== 'approve' && action !== 'resolve'"
            :unelevated="action === 'approve' || action === 'resolve'"
            :color="action === 'decline' || action === 'cancel' ? 'red-4' : 'primary'"
            :label="t('acquisition.' + (actionLabels[action] || action))"
            @click="send(action)"
            :disable="busy || (action === 'comment' && !text.trim())"
          />
        </div>
      </div>
    </section>
  </EntryCard>
</template>

<script setup>
import { computed, ref } from 'vue'
import { issueReasons, useAcquisition } from 'src/features/acquisition/useAcquisition'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'

const props = defineProps({
  row: { type: Object, required: true },
  expanded: Boolean,
  personal: Boolean,
})
const emit = defineEmits(['toggle', 'updated'])
const { t, busy, call } = useAcquisition()
const entry = computed(() => props.row.entry)
const issue = computed(() => Boolean(entry.value.reason))
const watch = computed(() => ['watching', 'matched'].includes(entry.value.status))
const open = computed(() =>
  watch.value ? props.personal : ['pending', 'waiting'].includes(entry.value.status),
)
const text = ref('')
const lastText = computed(() => entry.value.thread?.at(-1)?.text)
const actions = computed(() => {
  if (watch.value) return ['cancel']
  if (props.personal) return ['comment', 'cancel']
  return issue.value ? ['resolve', 'comment'] : ['approve', 'decline', 'comment']
})
const actionLabels = { comment: 'reply', cancel: 'withdraw' }
function date(value) {
  return (
    value && new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
  )
}
function status(value) {
  const aliases = {
    cancelled: 'withdrawn',
    waiting: 'waitingForRetry',
    watching: 'watchingForRelease',
    matched: 'releaseMatched',
  }
  return t('acquisition.' + (aliases[value] || value))
}

async function send(action) {
  if (busy.value) return
  const path = (issue.value ? 'issues/' : 'requests/') + entry.value.guid
  if (await call(path, { action, text: text.value.trim() })) {
    text.value = ''
    emit('updated')
  }
}
</script>

<style scoped lang="scss">
.status {
  color: #b6d6c6;
  background: #193028;
  padding: 4px 9px;
  flex-shrink: 0;
  max-width: 55%;
  overflow-wrap: normal;
  white-space: normal;
  &.open {
    background: rgba(var(--q-primary-rgb, 50, 114, 204), 0.18);
    color: #b7d6ff;
  }
}
.conversation {
  padding: 0 var(--inset, 16px) 14px;
  overflow-wrap: anywhere;
}
.conversation ol {
  margin: 14px 0;
  display: grid;
  gap: 12px;
  list-style: none;
}
.conversation li {
  border-inline-start: 2px solid #363636;
  padding-inline-start: 12px;
}
.note {
  white-space: pre-wrap;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 12px;
}
</style>
