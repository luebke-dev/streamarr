<template>
  <EntryList
    class="indexers"
    :embedded="embedded"
    :title="t('adminIndexers.title')"
    :add-label="t('adminIndexers.addIndexer')"
    :disable-add="loading || failed"
    :error="failed ? t('adminIndexers.loadError') : ''"
    :empty-label="t('adminIndexers.empty')"
    :no-results="t('adminIndexers.noResults')"
    :rows="rows"
    :loading="loading"
    :sort-fields="sortFields"
    :sort-label="t('adminIndexers.sort')"
    initial-sort="priority"
    @add="edit()"
  >
    <template #default="{ row }">
      <EntryCard
        :embedded="embedded"
        :label="row.label"
        :host="row.host"
        :info="row.details"
        :icon="
          row.type === 'torznab' ? 'mdi-share-variant-outline' : 'mdi-newspaper-variant-outline'
        "
        @edit="edit(row)"
        @remove="confirmDelete(row)"
      >
        <template #badge>
          <span
            v-if="row.enabled"
            class="enabled"
            role="img"
            :title="t('common.enabled')"
            :aria-label="t('common.enabled')"
          >
            <q-icon name="mdi-check-circle" size="17px" />
          </span>
          <span v-else class="disabled-label">{{ t('common.disabled') }}</span>
        </template>
        <template #caption>
          <q-item-label caption class="source-address" :title="row.host">
            {{ row.protocol }} · {{ row.host }}
          </q-item-label>
        </template>
        <div class="indexer-info">
          <EntryMetrics :items="row.metrics" />
          <div v-if="row.media || row.lastPoll" class="indexer-notes">
            <span v-if="row.media">{{ row.media }}</span>
            <span v-if="row.lastPoll" class="last-poll">
              {{ t('adminIndexers.lastRssPoll') }} · {{ row.lastPoll }}
            </span>
          </div>
        </div>
      </EntryCard>
    </template>
    <template #dialogs>
      <q-dialog v-if="embedded" :model-value="!!editor" persistent>
        <q-card flat dark bordered class="admin-card indexer-editor">
          <IndexerFormPage v-if="editor" embedded :indexer-id="editor.guid" @close="closeEditor" />
        </q-card>
      </q-dialog>
      <ConfirmDeleteDialog
        v-else
        v-model="showDeleteDialog"
        :message="t('adminIndexers.deleteConfirm', { name: itemToDelete?.label || '' })"
        :loading="deleting"
        @confirm="performDelete"
      />
    </template>
  </EntryList>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import EntryMetrics from 'src/shared/components/lists/EntryMetrics.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import IndexerFormPage from './IndexerFormPage.vue'
import { useListDelete } from 'src/shared/composables/useResourceList'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { listIndexers, deleteIndexer } from 'src/features/admin/acquisition/acquisitionAdminService'
import { settingsDateFormatter } from 'src/shared/composables/useMediaFormatters'
import { indexerMediaTypes } from 'src/features/admin/acquisition/indexers/indexerCategories'

const props = defineProps({ embedded: Boolean })
const { t, locale } = useI18n()
const formatTime = settingsDateFormatter({ locale, t })
const router = useRouter()
const q = useQuasar()
const editor = ref(null)
const indexers = ref([])
const loading = ref(false)
const loaded = ref(false)
const failed = ref(false)
const sortFields = [
  { key: 'priority', label: 'editIndexer.priority' },
  { key: 'label', label: 'adminIndexers.fields.label' },
  { key: 'type', label: 'adminIndexers.fields.type' },
  { key: 'host', label: 'common.host' },
  { key: 'created_at', label: 'adminIndexers.fields.createdAt' },
]

const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (row) => deleteIndexer(row.key),
  errorContext: 'indexers',
  refresh: load,
  onError: () => q.notify({ type: 'negative', message: t('adminIndexers.deleteError') }),
})

// Paths and query strings can contain credentials. Only the server name and port belong in the list.
function displayHost(value) {
  if (!value) return t('common.unknown')
  try {
    const url = new URL(/^https?:\/\//i.test(value) ? value : 'https://' + value)
    return url.host || t('common.unknown')
  } catch {
    return t('common.unknown')
  }
}
function describe(entry) {
  const host = displayHost(entry.host)
  const categories = entry.categories || []
  const kinds = new Set(categories.map((cat) => cat.category_type))
  const media = Object.entries(indexerMediaTypes)
    .filter(([key]) => kinds.has(key))
    .map(([, label]) => t(label))
    .join(' · ')
  const protocol =
    entry.type === 'newznab' ? 'Newznab' : entry.type === 'torznab' ? 'Torznab' : entry.type
  const created = entry.created_at && new Date(entry.created_at).toLocaleDateString(locale.value)
  const details = [protocol, created && t('adminIndexers.fields.createdAt') + ' ' + created]
    .filter(Boolean)
    .join(' · ')
  const supported = entry.supports_rss !== false
  const rssActive = entry.enabled && supported && entry.rss_enabled
  return {
    key: entry.guid,
    label: entry.label || host,
    type: entry.type,
    priority: entry.priority,
    enabled: entry.enabled,
    created_at: entry.created_at,
    protocol,
    host,
    media,
    details,
    searchTerms: [media, ...categories.map((c) => c.label)].join(' '),
    lastPoll: rssActive && entry.last_rss_sync_at && formatTime(entry.last_rss_sync_at),
    metrics: [
      { key: 'priority', label: t('editIndexer.priority'), value: entry.priority ?? '–' },
      { key: 'categories', label: t('editIndexer.categoriesStep'), value: categories.length },
      {
        key: 'rss',
        label: t('adminIndexers.rss'),
        value: !supported ? '–' : t(rssActive ? 'adminIndexers.rssOn' : 'adminIndexers.rssOff'),
        hint: !supported ? t('common.notSupported') : undefined,
      },
    ],
  }
}
const rows = computed(() => indexers.value.map(describe))

function edit(row) {
  if (props.embedded) {
    editor.value = { guid: row?.key }
    return
  }
  router.push(row ? '/admin/indexers/' + row.key + '/edit' : '/admin/indexers/create')
}
function closeEditor() {
  editor.value = null
  load()
}

let generation = 0
async function load() {
  const request = ++generation
  if (!loaded.value) loading.value = true
  try {
    const data = await listIndexers()
    if (request !== generation) return
    indexers.value = data
    loaded.value = true
    failed.value = false
  } catch {
    if (request === generation) failed.value = true
  } finally {
    if (request === generation) loading.value = false
  }
}

usePageRefresh(load, 30000, {
  immediate: true,
  enabled: () => !editor.value && !showDeleteDialog.value && !deleting.value && !loading.value,
})
</script>
<style scoped lang="scss">
.enabled {
  display: inline-flex;
  color: #59ddb2;
}
.disabled-label {
  background: #ffffff0d;
  color: #c8cbd1;
  padding: 4px 7px;
  font-size: 12px;
  border-radius: 6px;
}
.source-address {
  color: #b3b7be;
  margin-top: 6px;
  font-size: 13px;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.indexer-info {
  padding: 0 var(--inset) 16px;
}
.indexer-notes {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 16px;
  justify-content: space-between;
  margin-top: 12px;
  font-size: 13px;
  color: #c5cad1;
}
.last-poll {
  color: #a7acb6;
}
.indexer-editor {
  width: 760px;
  max-width: 95vw;
}
@container services (min-width: 700px) {
  .indexer-info {
    padding-left: calc(var(--inset) + 50px);
  }
}
</style>
