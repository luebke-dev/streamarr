<template>
  <EntryList
    :title="title"
    :rows="rows"
    :loading="loading"
    :error="error ? t('adminSettings.errors.loadFailed') : ''"
    :empty-label="accessVisible && view === 'requests' ? '' : t('acquisition.noEntriesOnThisPage')"
    :personal="personal"
    remote
  >
    <template v-if="view === 'requests'" #header>
      <AccessReviews
        :key="String(personal)"
        :personal="personal"
        @visible="accessVisible = $event"
      />
    </template>
    <template #default="{ row }">
      <MediaThreadCard
        :row="row"
        :expanded="opened === row.guid"
        :personal="personal"
        @toggle="opened = opened === row.guid ? null : row.guid"
        @updated="refresh"
      />
    </template>
    <template #more>
      <PageEndTrigger v-if="more && !loading && !error" @load="load(true)" />
    </template>
  </EntryList>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { acquisitionRequest } from 'src/features/acquisition/useAcquisition'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import MediaThreadCard from 'src/features/acquisition/MediaThreadCard.vue'
import AccessReviews from './AccessReviews.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'

const props = defineProps({ view: { type: String, required: true }, personal: Boolean })
const { t } = useI18n()
const accessVisible = ref(false)
const opened = ref(null)
const title = computed(() =>
  props.personal
    ? t(props.view === 'issues' ? 'acquisition.myIssues' : 'acquisition.myRequests')
    : t('acquisition.' + props.view),
)
const { rows, loading, error, more, load, refresh, search } = usePagedRows(fetchPage, {
  pageSize: 100,
  interval: 30000,
})
watch([() => props.view, () => props.personal], () => {
  opened.value = null
  search({})
})

async function fetchPage(_, page, size, signal) {
  const offset = (page - 1) * size
  const params = props.personal ? { offset, mine: true } : { offset }
  const data = await acquisitionRequest(props.view, { params, signal })
  return { items: data.map((row) => ({ ...row, guid: row.entry.guid })) }
}
</script>
