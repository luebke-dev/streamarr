<template>
  <EntryList
    :title="t('adminDownloads.title')"
    :loading="loading"
    :rows="filtered"
    :error="stale ? t('adminDownloads.loadError') : ''"
    :empty-label="t(filter === 'all' ? 'adminDownloads.emptyTitle' : 'common.noDownloadsFound')"
    :no-results="t('common.noDownloadsFound')"
    :page-size="24"
    :sort-fields="sortFields"
    :sort-label="t('adminDownloads.sort')"
    initial-sort="rank"
    :always-show-tools="rows.length > 3"
  >
    <template #header>
      <InstallationQueue />
      <section
        v-if="overview"
        class="overview admin-card"
        :aria-label="t('adminDownloads.control')"
      >
        <div class="summary">
          <q-icon
            class="admin-glyph"
            :name="paused ? 'mdi-pause' : 'mdi-download-network-outline'"
            size="21px"
          />
          <div>
            <strong>{{ rateLabel }}</strong>
            <router-link
              class="services"
              to="/admin/downloaders"
              :class="{ 'text-warning': unavailable.length }"
            >
              <q-icon v-if="unavailable.length" name="mdi-alert-circle-outline" />
              {{ servicesLabel }}
              <q-icon name="mdi-chevron-right" size="16px" />
            </router-link>
          </div>
        </div>
        <q-btn
          v-if="overview.paused != null"
          flat
          no-caps
          :aria-label="queueLabel"
          :icon="paused ? 'mdi-play' : 'mdi-pause'"
          :disable="!!busy"
          :loading="busy === 'queue'"
          @click="toggleQueue"
        >
          <span class="queue-label">{{ queueLabel }}</span><q-tooltip>{{ queueLabel }}</q-tooltip>
        </q-btn>
      </section>
      <q-banner v-if="error" rounded role="alert" class="bg-grey-10 text-warning q-mb-md">{{
        t(error)
      }}</q-banner>
      <div
        v-if="rows.length"
        class="filters"
        role="group"
        :aria-label="t('adminDownloads.filterByStatus')"
      >
        <q-btn
          v-for="tab in tabs"
          :key="tab.key"
          dense
          no-caps
          unelevated
          :color="filter === tab.key ? 'primary' : 'grey-10'"
          :text-color="filter === tab.key ? 'white' : 'grey-4'"
          :aria-pressed="filter === tab.key"
          @click="filter = tab.key"
        >
          {{ t('adminDownloads.tabs.' + tab.key) }} <span class="count">{{ tab.count }}</span>
        </q-btn>
        <q-btn
          v-if="filter === 'failed' && filtered.length"
          class="clear-failed"
          flat
          no-caps
          icon="mdi-trash-can-outline"
          :label="t('adminDownloads.clearFailed')"
          :disable="!!busy"
          @click="confirm(filtered, true)"
        />
      </div>
    </template>
    <template #default="{ row }">
      <DownloadEntry :row="row" :busy="busy" @toggle="toggle(row)" @remove="confirm([row])" />
    </template>
    <template #dialogs>
      <ConfirmDeleteDialog
        v-model="dialog"
        :message="t(bulk ? 'adminDownloads.confirmClearFailed' : 'adminDownloads.confirmDelete')"
        :loading="busy === 'delete'"
        @confirm="submit"
      >
        <q-card-section class="q-pt-none text-grey-4">{{ prompt }}</q-card-section>
      </ConfirmDeleteDialog>
    </template>
  </EntryList>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import InstallationQueue from 'src/features/admin/installations/InstallationQueue.vue'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import { formatSpeed } from 'src/shared/composables/useMediaFormatters'
import DownloadEntry from './DownloadEntry.vue'
import { downloadGroups } from './downloadRows'
import { useDownloadQueue } from './useDownloadQueue'

const { t } = useI18n()
const { overview, loading, stale, busy, error, rows, toggle, toggleQueue, remove } =
  useDownloadQueue()
const paused = computed(() => overview.value?.paused === true)
const queueLabel = computed(() =>
  t(paused.value ? 'adminDownloads.queue.resumeAll' : 'adminDownloads.queue.pauseAll'),
)
const clients = computed(() => overview.value?.downloaders ?? [])
const unavailable = computed(() => clients.value.filter((client) => !client.reachable))
const servicesLabel = computed(() => {
  if (unavailable.value.length) {
    return t('adminDownloads.unavailable', {
      names: unavailable.value.map((item) => item.label).join(', '),
    })
  }
  return [clients.value.length || '', t('adminDownloaders.title')].filter(Boolean).join(' ')
})
const rateLabel = computed(() => {
  if (paused.value) return t('adminDownloads.queue.paused')
  if (overview.value.speed_bps > 0) return formatSpeed(overview.value.speed_bps)
  const active = rows.value.filter((row) => row.group === 'active')
  if (active.length && active.every((row) => row.phase && row.phase !== 'recovering')) {
    return t('adminDownloads.queue.processing')
  }
  return overview.value.counts?.downloading ? '0 B/s' : t('adminDownloads.queue.idle')
})

const filter = ref('all')
const tabs = computed(() => {
  const counts = { all: rows.value.length }
  for (const { group } of rows.value) counts[group] = (counts[group] || 0) + 1
  return ['all', ...downloadGroups].map((key) => ({ key, count: counts[key] || 0 }))
})
const filtered = computed(() =>
  filter.value === 'all' ? rows.value : rows.value.filter((entry) => entry.group === filter.value),
)
const sortFields = [
  { key: 'rank', label: 'adminDownloads.columns.status' },
  { key: 'label', label: 'adminDownloads.columns.title' },
  { key: 'progress', label: 'adminDownloads.columns.progress' },
  { key: 'created_at', label: 'adminDownloads.columns.created' },
  { key: 'speed_bps', label: 'adminDownloads.columns.speed' },
  { key: 'total_bytes', label: 'adminDownloads.columns.size' },
  { key: 'downloader_name', label: 'adminDownloads.columns.downloader' },
]
const dialog = ref(false)
const bulk = ref(false)
const prompt = ref('')
let selection = []
function confirm(items, all = false) {
  selection = items.map((item) => item.guid)
  bulk.value = all
  prompt.value = all ? t('adminDownloads.selected', { count: selection.length }) : items[0].label
  dialog.value = true
}
async function submit() {
  // A refresh while confirming must never include an additional failure, or
  // remove a transfer that has since been retried.
  const failed = new Set(rows.value.filter((row) => row.group === 'failed').map((row) => row.guid))
  await remove(bulk.value ? selection.filter((id) => failed.has(id)) : selection)
  dialog.value = false
}
</script>

<style scoped lang="scss">
.overview,
.filters,
.summary {
  display: flex;
  align-items: center;
  gap: 12px;
}
.overview,
.filters {
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.overview {
  background: var(--admin-panel);
  border-radius: 15px;
  flex-wrap: nowrap;
  justify-content: space-between;
  padding: 14px var(--inset);
  strong {
    font-size: 17px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .q-btn {
    padding-inline: 8px;
  }
}
.summary {
  min-width: 0;
  gap: 14px;
  overflow-wrap: anywhere;
}
.services {
  display: block;
  color: #bbb;
  text-decoration: none;
  font-size: 13px;
  &:hover,
  &:focus-visible {
    text-decoration: underline;
  }
}
.filters {
  gap: 8px;
  .q-btn {
    padding: 5px 12px;
    min-height: 36px;
    font-size: 13px;
  }
  .count {
    margin-left: 8px;
    font-variant-numeric: tabular-nums;
    opacity: 0.8;
  }
  .clear-failed {
    margin-left: auto;
  }
}
.queue-label {
  margin-left: 8px;
}
@container admin-config (max-width: 485px) {
  .overview .queue-label {
    display: none;
  }
  .filters {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    .q-btn {
      padding-inline: 5px;
    }
    .clear-failed {
      grid-column: 1 / -1;
    }
  }
}
</style>
