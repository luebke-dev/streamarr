<template>
  <EntryList
    :title="title"
    :rows="rows"
    :loading="loading"
    :error="error ? t('adminSettings.errors.loadFailed') : ''"
    :empty-label="t('acquisition.noEntriesOnThisPage')"
    :personal="personal"
    remote
  >
    <template #default="{ row }">
      <MediaThreadCard
        v-if="row.entry"
        :row="row"
        :expanded="opened === row.guid"
        :personal="personal"
        @toggle="opened = opened === row.guid ? null : row.guid"
        @updated="refresh"
      />
      <EntryCard
        v-else
        :label="row.title"
        :icon="archived ? 'mdi-file-restore-outline' : 'mdi-magnify'"
        :to="archived ? undefined : '/media/' + row.guid"
        :editable="false"
      >
        <template #caption>
          <q-item-label v-if="row.at" caption>
            {{ new Date(row.at).toLocaleDateString() }}
          </q-item-label>
        </template>
        <template v-if="archived" #actions>
          <q-item-section side>
            <q-btn
              flat
              round
              icon="mdi-restore"
              :aria-label="t('acquisition.restore') + ' ' + row.title"
              :disable="busy"
              @click="restore(row)"
            >
              <q-tooltip>{{ t('acquisition.restore') }}</q-tooltip>
            </q-btn>
          </q-item-section>
        </template>
      </EntryCard>
    </template>
    <template #more>
      <PageEndTrigger v-if="more && !loading && !error" @load="load(true)" />
    </template>
  </EntryList>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { acquisitionRequest, useAcquisition } from 'src/features/acquisition/useAcquisition'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import MediaThreadCard from 'src/features/acquisition/MediaThreadCard.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'

const props = defineProps({ view: { type: String, required: true }, personal: Boolean })
const { t, busy, call } = useAcquisition()
const $q = useQuasar()
const opened = ref(null)
const archived = computed(() => props.view === 'replaced')
const title = computed(() =>
  props.personal
    ? t(props.view === 'issues' ? 'acquisition.myIssues' : 'acquisition.myRequests')
    : t('acquisition.' + props.view),
)
const { rows, loading, error, more, load, refresh, search } = usePagedRows(fetchPage, {
  pageSize: 100,
  interval: 30000,
  enabled: () => !busy.value,
})
watch([() => props.view, () => props.personal], () => {
  opened.value = null
  search({})
})

async function fetchPage(_, page, size, signal) {
  const offset = (page - 1) * size
  const params = props.personal ? { offset, mine: true } : { offset }
  const data = await acquisitionRequest(archived.value ? 'trash' : props.view, { params, signal })
  const items =
    archived.value || props.view === 'missing'
      ? data
      : data.map((row) => ({ ...row, guid: row.entry.guid }))
  return { items }
}

function restore(row) {
  $q.dialog({
    title: t('acquisition.restore'),
    message: t('acquisition.restoreConfirm', { path: row.title }),
    cancel: { label: t('common.cancel'), flat: true, noCaps: true },
    ok: { label: t('acquisition.restore'), noCaps: true },
  }).onOk(async () => {
    if (!busy.value && (await call('trash/' + row.guid, {}))) await refresh()
  })
}
</script>
