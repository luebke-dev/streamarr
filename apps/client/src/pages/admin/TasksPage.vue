<template>
  <q-page class="q-pa-md">
    <div class="text-h4 q-mb-sm">{{ $t('adminTasks.title') }}</div>
    <div class="text-subtitle1 text-grey-7 q-mb-lg">{{ $t('adminTasks.subtitle') }}</div>

    <section class="admin-card q-pa-md q-mb-lg">
      <div class="row items-center justify-between">
        <h2 class="text-h6 q-ma-none">{{ t('adminTasks.live') }} · {{ live.length }}</h2>
        <q-btn
          flat
          round
          dense
          icon="mdi-refresh"
          :aria-label="t('sessionsPage.refresh')"
          :loading="liveLoading"
          @click="loadLive"
        />
      </div>
      <div v-if="liveFailed" role="alert" class="text-warning">{{ t('adminTasks.loadError') }}</div>
      <div v-else-if="!live.length && !liveLoading" class="text-grey-5">
        {{ t('adminTasks.idle') }}
      </div>
      <div v-for="row in live" :key="row.run_id" class="live-row">
        <div class="row items-center q-col-gutter-sm">
          <div class="col" style="overflow-wrap: anywhere">
            <strong>{{ knownTask(row) ? taskName(knownTask(row)) : row.task_id }}</strong>
            <div class="text-grey-5">
              {{ shortRunId(row.run_id) }} · {{ formatTime(row.elapsed) }}
              <template v-if="row.done != null">
                · {{ row.done }}<template v-if="row.total"> / {{ row.total }}</template>
                {{ t(row.total ? 'adminTasks.units' : 'adminTasks.documents') }}</template
              >
            </div>
          </div>
          <q-btn
            v-if="row.cancellable"
            flat
            no-caps
            icon="mdi-stop"
            color="warning"
            :disable="row.stopping"
            :label="t(row.stopping ? 'adminTasks.stopping' : 'adminTasks.stop')"
            @click="confirmStop(row)"
          />
        </div>
        <q-linear-progress
          class="q-mt-sm"
          rounded
          color="teal-4"
          :indeterminate="!row.total"
          :value="row.total ? row.done / row.total : 0"
        />
      </div>
    </section>
    <AsyncState :loading="loading" :error="error" :retry="refresh">
      <div v-for="category in categories" :key="category.id" class="q-mb-lg">
        <div class="text-overline text-grey-6 q-mb-sm">{{ categoryLabel(category.id) }}</div>
        <div class="row q-gutter-md">
          <q-card
            v-for="task in tasksByCategory(category.id)"
            :key="task.id"
            flat
            bordered
            class="task-card"
          >
            <q-card-section>
              <div class="row items-start no-wrap">
                <q-icon
                  :name="categoryIcon(task.category)"
                  size="1.6rem"
                  :color="categoryColor(task.category)"
                  class="q-mr-md q-mt-xs"
                />
                <div class="col">
                  <div class="text-subtitle1 text-weight-medium">{{ taskName(task) }}</div>
                  <div class="text-body2 text-grey-6 q-mt-xs">{{ taskDesc(task) }}</div>
                </div>
              </div>
            </q-card-section>
            <q-card-actions align="right">
              <q-btn
                color="primary"
                :label="
                  runningTask === task.id ? $t('adminTasks.running') : $t('adminTasks.runTask')
                "
                :loading="runningTask === task.id"
                :disable="!!runningTask || isRunning(task)"
                icon="mdi-play"
                no-caps
                @click="runTask(task)"
              />
            </q-card-actions>
          </q-card>
        </div>
      </div>
    </AsyncState>

    <q-card flat bordered class="q-mt-lg">
      <q-card-section class="row items-center justify-between">
        <div class="text-h6">{{ $t('adminTasks.runHistory') }}</div>
        <div class="row q-gutter-sm">
          <q-select
            v-model="historyStatus"
            :options="historyStatusOptions"
            dense
            outlined
            emit-value
            map-options
            style="min-width: 160px"
            @update:model-value="loadTaskHistory"
          />
          <q-btn flat round dense icon="mdi-refresh" @click="loadTaskHistory" />
        </div>
      </q-card-section>
      <q-table
        :rows="historyRows"
        :columns="historyColumns"
        row-key="guid"
        :loading="historyLoading"
        flat
        bordered
        dark
        :pagination="{ rowsPerPage: 10 }"
      >
        <template #body-cell-message="props">
          <q-td :props="props" style="white-space: normal; overflow-wrap: anywhere">
            <div>{{ props.row.message }}</div>
            <div v-if="props.row.error" class="text-negative">{{ props.row.error }}</div>
            <q-btn
              v-if="props.row.event_type === 'task.failed' && props.row.task"
              flat
              no-caps
              dense
              icon="mdi-replay"
              :disable="!!runningTask || isRunning(props.row.task)"
              :label="t('adminTasks.retry')"
              @click="runTask(props.row.task)"
            />
          </q-td>
        </template>
        <template v-slot:body-cell-status="props">
          <q-td :props="props">
            <q-chip
              size="sm"
              :color="historyStatusColor(props.row.status)"
              text-color="white"
              :label="props.row.statusLabel"
            />
          </q-td>
        </template>
        <template v-slot:body-cell-run_id="props">
          <q-td :props="props">
            <q-btn
              flat
              dense
              no-caps
              color="primary"
              :label="shortRunId(props.row.runId)"
              @click="loadTaskRun(props.row.runId)"
            />
          </q-td>
        </template>
        <template v-slot:body-cell-created_at="props">
          <q-td :props="props">{{ formatDateTime(props.row.created_at) }}</q-td>
        </template>
      </q-table>
    </q-card>

    <q-dialog v-model="showRunDialog">
      <q-card style="width: 540px; max-width: 94vw">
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
import { ref, computed, onMounted } from 'vue'
import { Dialog, Notify } from 'quasar'
import { libraryScanTask, scanErrorState } from 'src/composables/useLibraryScan'
import { useInterval } from 'src/composables/useInterval'
import { formatTime } from 'src/composables/useMediaFormatters'
import { useI18n } from 'vue-i18n'
import { logger } from 'src/utils/logger'
import {
  getTasks,
  getRunningTasks,
  stopRunningTask,
  runTask as runTaskApi,
  getTaskHistory,
  getTaskRun,
} from 'src/services/systemAdminService'
import { useAsyncResource } from 'src/composables/useAsyncResource'
import AsyncState from 'src/components/AsyncState.vue'

const { t } = useI18n()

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
    if (ended) await loadTaskHistory()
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
useInterval(loadLive, 5000, { immediate: true, runImmediately: true })
const runningTask = ref(null)
const taskHistory = ref([])
const historyLoading = ref(false)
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

const historyColumns = computed(() => [
  {
    name: 'created_at',
    label: t('adminTasks.createdAt'),
    field: 'created_at',
    align: 'left',
  },
  {
    name: 'status',
    label: t('adminTasks.status'),
    field: 'event_type',
    align: 'left',
  },
  {
    name: 'run_id',
    label: t('adminTasks.runId'),
    field: 'extra_data',
    align: 'left',
  },
  {
    name: 'duration',
    label: t('adminTasks.duration'),
    field: 'duration',
    format: (v) => (v == null ? '–' : v < 1 ? '< 1 s' : formatTime(Math.floor(v))),
    align: 'left',
  },
  {
    name: 'message',
    label: t('adminTasks.message'),
    field: 'message',
    align: 'left',
  },
])

const categories = computed(() => {
  const seen = new Set()
  const result = []
  for (const task of tasks.value || []) {
    if (!seen.has(task.category)) {
      seen.add(task.category)
      result.push({ id: task.category })
    }
  }
  return result
})

function tasksByCategory(category) {
  return (tasks.value || []).filter((t) => t.category === category)
}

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

function categoryColor(category) {
  const map = {
    library: 'primary',
    downloads: 'primary',
    metadata: 'secondary',
    cleanup: 'warning',
    search: 'info',
  }
  return map[category] ?? 'grey'
}

function taskName(task) {
  const key = `adminTasks.${task.id}_name`
  const val = t(key)
  return val !== key ? val : task.name
}

function taskDesc(task) {
  const key = `adminTasks.${task.id}_desc`
  const val = t(key)
  return val !== key ? val : task.description
}

async function runTask(task) {
  runningTask.value = task.id
  try {
    await runTaskApi(task.id)
    Notify.create({ type: 'positive', message: t('adminTasks.successMessage') })
    await Promise.all([loadLive(), loadTaskHistory()])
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
  if (status === 'failed') return 'negative'
  if (status === 'completed') return 'positive'
  if (status === 'queued') return 'info'
  return 'grey'
}

function formatDateTime(value) {
  return value ? new Date(value).toLocaleString() : '-'
}

async function loadTaskHistory() {
  historyLoading.value = true
  try {
    const data = await getTaskHistory({ status: historyStatus.value, per_page: 50 })
    taskHistory.value = data.items || []
  } catch (err) {
    logger.error('Failed to load task history:', err)
  } finally {
    historyLoading.value = false
  }
}

async function loadTaskRun(runId) {
  if (!runId) return
  try {
    const data = await getTaskRun(runId)
    selectedRun.value = data
    showRunDialog.value = true
  } catch (err) {
    logger.error('Failed to load task run:', err)
  }
}

onMounted(() => {
  loadTaskHistory()
})
</script>

<style scoped>
.task-card {
  min-width: min(320px, 100%);
  max-width: 420px;
  flex: 1;
}
.live-row {
  border-top: 1px solid #ffffff16;
  padding: 14px 0;
}
</style>
