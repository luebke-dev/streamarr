<template>
  <q-page class="admin-config tasks">
    <section :aria-label="t('adminTasks.live')" class="live" aria-live="polite">
      <q-banner v-if="liveFailed" role="alert" rounded class="bg-grey-10 text-warning">{{
        t('adminTasks.loadError')
      }}</q-banner>
      <template v-else-if="live.length">
        <h2 class="section-title">{{ t('adminTasks.live') }} · {{ live.length }}</h2>
        <q-list dark class="admin-directory">
          <AdminServiceCard
            :editable="false"
            v-for="row in live"
            :key="row.run_id"
            class="live-row"
            icon="mdi-progress-clock"
            :label="knownTask(row) ? taskName(knownTask(row)) : row.task_id"
          >
            <template #caption>
              <q-item-label caption>
                {{ shortRunId(row.run_id) }} · {{ formatTime(row.elapsed) }}
                <template v-if="row.done != null">
                  · {{ row.done }}<template v-if="row.total"> / {{ row.total }}</template>
                  {{ t(row.total ? 'adminTasks.units' : 'adminTasks.documents') }}
                </template>
              </q-item-label>
            </template>
            <template #actions>
              <q-item-section v-if="row.cancellable" side>
                <q-btn
                  round
                  flat
                  icon="mdi-stop"
                  color="warning"
                  :disable="row.stopping"
                  :aria-label="t(row.stopping ? 'adminTasks.stopping' : 'adminTasks.stop')"
                  @click="confirmStop(row)"
                >
                  <q-tooltip>{{
                    t(row.stopping ? 'adminTasks.stopping' : 'adminTasks.stop')
                  }}</q-tooltip>
                </q-btn>
              </q-item-section>
            </template>
            <q-linear-progress
              color="primary"
              :indeterminate="!row.total"
              :value="row.total ? row.done / row.total : 0"
            />
          </AdminServiceCard>
        </q-list>
      </template>
      <div v-else class="idle text-grey-5">
        <q-icon name="mdi-check-circle-outline" size="18px" />{{ t('adminTasks.idle') }}
      </div>
    </section>

    <q-tabs
      v-model="tab"
      dense
      no-caps
      align="left"
      class="tab-bar"
      active-color="white"
      indicator-color="primary"
    >
      <q-tab name="catalog" :label="t('adminTasks.available')" />
      <q-tab name="history" :label="t('adminTasks.runHistory')" />
    </q-tabs>

    <section v-if="tab === 'catalog'" :aria-label="t('adminTasks.available')">
      <q-input
        v-model="filter"
        clearable
        outlined
        dense
        dark
        class="tools"
        :label="t('common.search')"
      >
        <template #prepend><q-icon name="mdi-magnify" size="20px" /></template>
      </q-input>
      <AsyncState :loading="loading" :error="error" :retry="refresh">
        <p v-if="!categories.size" class="text-grey-5" role="status">
          {{ t('searchResultsPage.noResults') }}
        </p>
        <section v-for="[category, items] in categories" :key="category">
          <h2 class="section-title">{{ categoryLabel(category) }}</h2>
          <q-list dark class="admin-directory">
            <AdminServiceCard
              :editable="false"
              v-for="task in items"
              :key="task.id"
              :label="taskName(task)"
              :icon="categoryIcon(category)"
            >
              <template #caption>
                <q-item-label caption>{{ taskDesc(task) }}</q-item-label>
              </template>
              <template #actions>
                <q-item-section side>
                  <q-btn
                    round
                    flat
                    icon="mdi-play"
                    color="primary"
                    :loading="runningTask === task.id"
                    :disable="!!runningTask || isRunning(task)"
                    :aria-label="
                      t(isRunning(task) ? 'adminTasks.running' : 'adminTasks.runTask') +
                      ' · ' +
                      taskName(task)
                    "
                    @click="requestRun(task)"
                  >
                    <q-tooltip>{{ t('adminTasks.runTask') }}</q-tooltip>
                  </q-btn>
                </q-item-section>
              </template>
            </AdminServiceCard>
          </q-list>
        </section>
      </AsyncState>
    </section>
    <section v-else :aria-label="t('adminTasks.runHistory')">
      <q-select
        v-model="historyStatus"
        class="tools"
        :label="t('adminTasks.status')"
        :options="historyStatusOptions"
        dense
        outlined
        dark
        emit-value
        map-options
        @update:model-value="(status) => filterHistory({ status })"
      />
      <q-banner v-if="historyError" rounded role="alert" class="bg-grey-10 text-warning">{{
        t('adminTasks.loadError')
      }}</q-banner>
      <p v-else-if="!historyLoading && !historyRows.length" role="status" class="text-grey-5">
        {{ t('adminTasks.noHistory') }}
      </p>
      <q-list dark class="history">
        <AdminServiceCard
          :editable="false"
          v-for="row in historyRows"
          :key="row.guid"
          :icon="categoryIcon(row.task?.category)"
          :label="row.message"
        >
          <template #caption>
            <q-item-label caption>
              <span :class="'text-' + historyStatusColor(row.status)">{{ row.statusLabel }}</span>
              · {{ formatDateTime(row.created_at) }}
              <template v-if="row.duration != null"> · {{ formatDuration(row.duration) }}</template>
            </q-item-label>
            <q-item-label v-if="row.error" class="text-red-4" caption>{{ row.error }}</q-item-label>
          </template>
          <template #actions>
            <q-item-section side>
              <div class="row no-wrap">
                <q-btn
                  v-if="row.status === 'failed' && row.task"
                  flat
                  round
                  icon="mdi-replay"
                  :disable="!!runningTask || isRunning(row.task)"
                  :aria-label="t('adminTasks.retry') + ' · ' + row.message"
                  @click="requestRun(row.task)"
                  ><q-tooltip>{{ t('adminTasks.retry') }}</q-tooltip></q-btn
                >
                <q-btn
                  v-if="row.runId"
                  flat
                  round
                  icon="mdi-chevron-right"
                  :aria-label="t('adminTasks.runDetails') + ' · ' + shortRunId(row.runId)"
                  @click="loadTaskRun(row.runId)"
                  ><q-tooltip
                    >{{ t('adminTasks.runDetails') }} · {{ shortRunId(row.runId) }}</q-tooltip
                  ></q-btn
                >
              </div>
            </q-item-section>
          </template>
        </AdminServiceCard>
      </q-list>
      <q-linear-progress v-if="historyLoading" indeterminate class="q-mt-sm" />
      <PageEndTrigger v-else-if="historyMore && !historyError" @load="loadMoreHistory(true)" />
    </section>
    <q-dialog v-model="showRunDialog">
      <q-card
        dark
        class="admin-card"
        style="width: 540px; max-width: 94vw; overflow-wrap: anywhere"
      >
        <q-card-section>
          <div class="text-h6">{{ $t('adminTasks.runDetails') }}</div>
          <div class="text-caption text-grey-6">{{ selectedRun?.run_id }}</div>
        </q-card-section>
        <q-card-section v-if="selectedRun">
          <q-list dense bordered separator>
            <q-item v-for="event in runEvents" :key="event.guid">
              <q-item-section>
                <q-item-label>{{ event.message }}</q-item-label>
                <q-item-label v-if="event.error" class="text-negative">{{
                  event.error
                }}</q-item-label>
                <q-item-label caption>
                  {{ formatDateTime(event.created_at) }} · {{ event.statusLabel }}
                </q-item-label>
              </q-item-section>
            </q-item>
          </q-list>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn flat :label="$t('common.close')" v-close-popup />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script setup>
import { useAdminRefresh } from 'src/composables/useAdminRefresh'
import { ref, computed, watch } from 'vue'
import { Dialog, Notify } from 'quasar'
import { libraryScanTask, scanErrorState } from 'src/composables/useLibraryScan'
import AdminServiceCard from 'src/components/admin/AdminServiceCard.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'
import { useAdminPages } from 'src/composables/useAdminPages'
import { useAdminNameFilter } from 'src/composables/useAdminCrudList'
import { formatTime } from 'src/composables/useMediaFormatters'
import { useI18n } from 'vue-i18n'
import { logger } from 'src/shared/utils/logger'
import {
  getTasks,
  getRunningTasks,
  stopRunningTask,
  runTask as runTaskApi,
  getTaskHistory,
  getTaskRun,
} from 'src/services/systemAdminService'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import AsyncState from 'src/components/AsyncState.vue'

const { t, te, locale } = useI18n()
const tab = ref('catalog')
const historyVisible = () => tab.value === 'history'

const {
  data: tasks,
  loading,
  error,
  refresh,
} = useAsyncResource(async () => await getTasks(), {
  initial: [],
  immediate: true,
})

const live = ref([])
const liveLoading = ref(false)
const liveFailed = ref(false)
const knownTask = (row) => tasks.value?.find((task) => task.id === row.task_id)
const isRunning = (task) => live.value.some((row) => row.task_id === task.id)
async function loadLive() {
  if (liveLoading.value || document.hidden) return
  liveLoading.value = true
  try {
    const rows = await getRunningTasks()
    const ended = live.value.some((prev) => !rows.some((row) => row.run_id === prev.run_id))
    live.value = rows
    liveFailed.value = false
    if (ended && historyVisible()) await loadTaskHistory()
  } catch {
    liveFailed.value = true
    live.value = []
  } finally {
    liveLoading.value = false
  }
}
function confirmStop(row) {
  Dialog.create({
    title: t('adminTasks.stop'),
    message: t('adminTasks.stopHint', {
      name: taskName(knownTask(row) || { id: row.task_id, name: row.task_id }),
    }),
    cancel: true,
  }).onOk(async () => {
    try {
      await stopRunningTask(row.run_id)
    } catch {
      Notify.create({ type: 'negative', message: t('adminTasks.stopError') })
    }
    await loadLive()
  })
}
useAdminRefresh(loadLive, 5000, { immediate: true })
const runningTask = ref(null)
const {
  rows: taskHistory,
  loading: historyLoading,
  error: historyError,
  more: historyMore,
  load: loadMoreHistory,
  refresh: loadTaskHistory,
  search: filterHistory,
} = useAdminPages(
  ({ status = 'all' }, page, per_page, signal) =>
    getTaskHistory({ status, page, per_page }, signal),
  { interval: 30000, enabled: historyVisible },
)
watch(tab, () => {
  if (historyVisible()) void loadTaskHistory()
})
const historyStatus = ref('all')
const showRunDialog = ref(false)
const selectedRun = ref(null)

const historyStatusOptions = computed(() => [
  { value: 'all', label: t('adminTasks.historyAll') },
  { value: 'queued', label: t('adminTasks.historyQueued') },
  { value: 'completed', label: t('adminTasks.historyCompleted') },
  { value: 'cancelled', label: t('adminTasks.cancelled') },
  { value: 'failed', label: t('adminTasks.historyFailed') },
])

const { filter, filteredRows } = useAdminNameFilter(tasks, (task) =>
  [taskName(task), taskDesc(task), categoryLabel(task.category)].join(' '),
)
const categories = computed(() => {
  const groups = new Map()
  for (const task of filteredRows.value) {
    if (!groups.has(task.category)) groups.set(task.category, [])
    groups.get(task.category).push(task)
  }
  return groups
})

function categoryLabel(category) {
  const map = {
    library: t('adminTasks.categoryLibrary'),
    downloads: t('adminTasks.categoryDownloads'),
    metadata: t('adminTasks.categoryMetadata'),
    cleanup: t('adminTasks.categoryCleanup'),
    search: t('adminTasks.categorySearch'),
  }
  return map[category] ?? category
}

function categoryIcon(category) {
  const map = {
    library: 'mdi-bookshelf',
    downloads: 'mdi-download',
    metadata: 'mdi-database-refresh',
    cleanup: 'mdi-broom',
    search: 'mdi-magnify',
  }
  return map[category] ?? 'mdi-cog'
}

function taskName(task) {
  const key = `adminTasks.${task.id}_name`
  return te(key) ? t(key) : task.name
}

function taskDesc(task) {
  const key = `adminTasks.${task.id}_desc`
  return te(key) ? t(key) : task.description
}

function requestRun(task) {
  if (task.id !== 'cleanup_expired_invites') return runTask(task)
  Dialog.create({
    title: taskName(task),
    message: t('adminTasks.confirmInviteCleanup'),
    ok: { label: t('common.delete'), color: 'negative', noCaps: true },
    cancel: { label: t('common.cancel'), flat: true, noCaps: true },
    focus: 'cancel',
  }).onOk(() => runTask(task))
}

async function runTask(task) {
  if (runningTask.value || isRunning(task)) return
  runningTask.value = task.id
  try {
    await runTaskApi(task.id)
    Notify.create({ type: 'positive', message: t('adminTasks.successMessage') })
    await Promise.all([loadLive(), historyVisible() && loadTaskHistory()])
  } catch (err) {
    Notify.create({ type: 'negative', message: t('adminTasks.errorMessage') })
    logger.error('Failed to run task:', err)
  } finally {
    runningTask.value = null
  }
}

function taskEventExtra(entry) {
  if (!entry?.extra_data) return {}
  try {
    return JSON.parse(entry.extra_data) || {}
  } catch {
    return {}
  }
}

function formatEvent(entry) {
  const extra = taskEventExtra(entry)
  const task = knownTask(extra)
  const status = extra.status || entry.event_type?.replace(/^task\./, '')
  const statusLabel = historyStatusOptions.value.find((option) => option.value === status)?.label
  const scanFailed = extra.task_id === libraryScanTask && status === 'failed'
  return {
    ...entry,
    task,
    status,
    statusLabel: statusLabel || status,
    runId: extra.run_id,
    duration: extra.duration_seconds,
    message: task ? taskName(task) : entry.message,
    error: scanFailed ? t('setupGuide.' + scanErrorState(extra.error)) : extra.error,
  }
}

const historyRows = computed(() => taskHistory.value.map(formatEvent))
const runEvents = computed(() => (selectedRun.value?.events || []).map(formatEvent))

function shortRunId(runId) {
  return runId ? runId.slice(0, 8) : '-'
}

function historyStatusColor(status) {
  if (status === 'failed') return 'red-4'
  if (status === 'completed') return 'positive'
  if (status === 'queued') return 'info'
  return 'grey'
}

function formatDateTime(value) {
  return value ? new Date(value).toLocaleString(locale.value) : '-'
}

function formatDuration(value) {
  return value < 1 ? '< 1 s' : formatTime(Math.floor(value))
}

async function loadTaskRun(runId) {
  if (!runId) return
  try {
    const data = await getTaskRun(runId)
    selectedRun.value = data
    showRunDialog.value = true
  } catch (err) {
    Notify.create({ type: 'negative', message: t('adminTasks.loadError') })
    logger.error('Failed to load task run:', err)
  }
}
</script>

<style scoped lang="scss">
.tasks {
  --inset: clamp(14px, 3vw, 22px);
  padding-bottom: 48px;
  :deep(.q-item__label--caption) {
    color: #b4b8c2;
    line-height: 1.45 !important;
  }
  :deep(.q-field__control) {
    border-radius: 9px;
  }
}
.live {
  margin-bottom: 16px;
}
.live-row {
  overflow: hidden;
}
.idle,
.section-title {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 14px;
  line-height: 1.4;
}
.section-title {
  margin: 22px 0 10px;
  font-weight: 600;
  color: #d5d9e2;
  letter-spacing: 0.01em;
}
.live .section-title {
  margin-top: 0;
}
.tab-bar {
  border-bottom: 1px solid var(--admin-line);
  margin: 0 0 16px;
}
.tools {
  max-width: 540px;
  margin-bottom: 16px;
}
.history {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
}
</style>
