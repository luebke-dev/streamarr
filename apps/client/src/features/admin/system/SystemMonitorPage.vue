<template>
  <q-page class="monitor admin-config">
    <div class="monitor-tools">
      <div class="times">
        <q-icon name="mdi-clock-outline" size="17px" />
        <span>{{ latest ? tr('sample', { time: time(latest.at) }) : tr('waiting') }}</span>
      </div>
      <q-select
        v-if="groups.length > 1"
        v-model="selected"
        :options="options"
        emit-value
        map-options
        dense
        dark
        outlined
        :aria-label="tr('allHosts')"
      />
    </div>
    <div v-if="error || stale" role="alert" class="text-warning q-mb-md">
      <q-icon name="mdi-alert-outline" /> {{ tr(error ? 'unavailable' : 'stale') }}
    </div>
    <q-skeleton v-if="!snapshot && !error" dark height="180px" class="rounded-borders" />
    <div v-if="snapshot" class="columns">
      <div class="stack">
        <AdminPanel v-for="group in charts" :key="group.id" :icon="group.icon" :title="group.name">
          <template v-if="history.length > 1" #extra>
            <span class="time-span">{{ time(history[0].at) }} – {{ time(latest.at) }}</span>
          </template>
          <div
            v-if="group.status !== 'ok'"
            class="node-state"
            :class="{ 'text-warning': group.status === 'unavailable' }"
          >
            {{ group.statusLabel }}
          </div>
          <div v-for="row in group.rows" :key="row.id" class="instrument">
            <h3 v-if="row.name"><q-icon name="mdi-expansion-card" /> {{ row.name }}</h3>
            <div class="charts">
              <article
                v-for="card in row.metrics"
                :key="card.key"
                class="chart"
                :style="{ '--accent': card.color }"
              >
                <div class="chart-title">
                  {{ card.title
                  }}<span v-if="row.name" class="chart-device"> · {{ row.name }}</span>
                </div>
                <strong>{{ card.value }}</strong>
                <svg
                  v-if="history.length > 1"
                  viewBox="0 0 240 52"
                  preserveAspectRatio="none"
                  aria-hidden="true"
                >
                  <path d="M0 13H240M0 26H240M0 39H240" stroke="#ffffff13" />
                  <path
                    :d="card.line"
                    stroke="currentColor"
                    stroke-width="2"
                    fill="none"
                    vector-effect="non-scaling-stroke"
                    stroke-linecap="round"
                  />
                </svg>
              </article>
            </div>
          </div>
        </AdminPanel>
        <p v-if="charts.length" class="legend">{{ tr('scope') }}</p>
        <AdminPanel :title="tr('storage')" icon="mdi-harddisk">
          <div v-if="!disks.length" class="node-state">{{ tr('waiting') }}</div>
          <div v-for="disk in disks" :key="disk.id" class="disk">
            <div class="line">
              <span>{{ disk.name }}</span>
              <span>{{ disk.percent == null ? '–' : Math.round(disk.percent * 100) + ' %' }}</span>
            </div>
            <q-linear-progress
              v-if="disk.percent != null"
              rounded
              size="6px"
              :value="disk.percent"
              :aria-label="disk.name"
              :color="disk.percent >= 0.9 ? 'warning' : 'teal-4'"
            />
            <div v-if="disk.percent != null" class="line volumes">
              <span>{{ formatFileSize(disk.used) }} / {{ formatFileSize(disk.total) }}</span>
              <svg
                v-if="history.length > 1"
                viewBox="0 0 240 52"
                width="100"
                height="22"
                aria-hidden="true"
              >
                <path
                  :d="disk.line"
                  stroke="#56e0bc"
                  stroke-width="1.5"
                  fill="none"
                  vector-effect="non-scaling-stroke"
                />
              </svg>
            </div>
          </div>
        </AdminPanel>
      </div>
      <aside class="stack">
        <AdminPanel
          :title="tr('services')"
          icon="mdi-lan-connect"
          :count="checks.length"
          to="/admin/tasks"
          :action="t('adminMenu.tasks')"
        >
          <div v-for="row in checks" :key="row.id" class="check">
            <div>
              <span>{{ row.name }}</span>
              <div v-if="row.at" class="checked-at">
                {{ new Date(row.at * 1000).toLocaleString(locale) }}
              </div>
            </div>
            <span
              class="service-state"
              :class="row.ok == null ? 'text-grey-5' : row.ok ? 'text-teal-4' : 'text-warning'"
            >
              <q-icon
                size="18px"
                :name="
                  row.ok == null
                    ? 'mdi-help-circle-outline'
                    : row.ok
                      ? 'mdi-check-circle-outline'
                      : 'mdi-alert-outline'
                "
              />
              {{ tr(row.ok == null ? 'unknown' : row.ok ? 'ok' : 'failed') }}
            </span>
          </div>
        </AdminPanel>
        <p class="legend">{{ tr('passive') }}</p>
      </aside>
    </div>
  </q-page>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import { getSystemMonitor } from 'src/features/admin/system/systemAdminService'
import { isStale, resourceGroups } from 'src/features/admin/dashboard/systemResources'
const { t, te, locale } = useI18n()
const tr = (key, values) => t('systemMonitor.' + key, values || {})
const time = (ts) => new Date(ts * 1000).toLocaleTimeString(locale.value)
const snapshot = ref(null)
const error = ref(false)
const history = computed(() => snapshot.value?.history || [])
const latest = computed(() => history.value.at(-1))
const stale = computed(() => isStale(snapshot.value))
async function load() {
  try {
    snapshot.value = await getSystemMonitor()
    error.value = false
  } catch {
    error.value = true
  }
}
usePageRefresh(load, 15000, { immediate: true })
const checks = computed(() => {
  const s = snapshot.value
  const result = Object.entries(s?.checks || {})
    .filter(([key]) => key !== 'coordinator' || !latest.value?.hosts?.length)
    .map(([key, ok]) => ({
      id: key,
      name: tr(key),
      ok: error.value ? null : ok,
    }))
  for (const host of latest.value?.hosts || []) {
    result.push({
      id: 'host-' + host.id,
      name: host.name,
      ok: error.value || stale.value ? null : host.status !== 'unavailable',
    })
  }
  for (const key of ['downloaders', 'indexers']) {
    if (!s?.[key]) result.push({ id: key, name: tr(key), ok: null })
    else
      for (const [index, row] of s[key].entries())
        result.push({
          ...row,
          id: key + '-' + index,
          name: tr(key) + ' · ' + row.name,
          ok: error.value ? null : row.ok,
        })
  }
  return result.sort((a, b) => Number(b.ok === false) - Number(a.ok === false))
})
function series(values, max = 100) {
  const ceiling = max || Math.max(1, ...values.filter(Number.isFinite))
  const span = latest.value.at - history.value[0].at
  let line = '',
    move = true
  values.forEach((v, i) => {
    if (!Number.isFinite(v)) {
      move = true
      return
    }
    const x = span ? (240 * (history.value[i].at - history.value[0].at)) / span : 0
    const y = 50 - 48 * Math.min(1, Math.max(0, v / ceiling))
    if (i && history.value[i].at - history.value[i - 1].at > snapshot.value.interval * 3)
      move = true
    line += (move ? 'M' : 'L') + x.toFixed(1) + ' ' + y.toFixed(1)
    move = false
  })
  return line
}
const disks = computed(() =>
  Object.entries(latest.value?.storage || {}).map(([id, value]) => ({
    ...value,
    id,
    name: te('systemMonitor.' + id) ? tr(id) : id.replaceAll('_', ' '),
    line: series(
      history.value.map((point) => {
        const sample = point.storage?.[id]
        return sample?.total ? (100 * sample.used) / sample.total : null
      }),
    ),
    percent:
      value.total > 0 && Number.isFinite(value.used)
        ? Math.min(1, Math.max(0, value.used / value.total))
        : null,
  })),
)
const groups = computed(() => resourceGroups(history.value, tr))
const selected = ref('')
const options = computed(() => [
  { value: '', label: tr('allHosts') },
  ...groups.value.map((group) => ({ value: group.id, label: group.name })),
])
watch(groups, (rows) => {
  if (rows.length <= 1 || !rows.some((row) => row.id === selected.value)) selected.value = ''
})
const charts = computed(() =>
  groups.value
    .filter((group) => !selected.value || group.id === selected.value)
    .map((group) => ({
      ...group,
      rows: group.rows.map((row) => ({
        ...row,
        metrics: row.metrics.map((metric) => ({
          ...metric,
          line: series(metric.values, metric.rate ? null : 100),
        })),
      })),
    })),
)
</script>
<style scoped lang="scss">
.monitor {
  font-variant-numeric: tabular-nums;
  --gap: clamp(14px, 2vw, 22px);
  --muted: #a7acb6;
}
.columns,
.stack {
  display: grid;
  min-width: 0;
  gap: var(--gap);
  align-content: start;
}
.columns {
  grid-template-columns: minmax(0, 1.8fr) minmax(300px, 1fr);
}
.monitor-tools,
.check,
.line,
.times,
.service-state {
  display: flex;
  align-items: center;
  gap: 7px;
}
.monitor-tools,
.check,
.line {
  justify-content: space-between;
  flex-wrap: wrap;
  overflow-wrap: anywhere;
}
.monitor-tools {
  margin-bottom: var(--gap);
  gap: 12px;
  .q-field {
    width: min(300px, 100%);
  }
  :deep(.q-field__control) {
    border-radius: 9px;
  }
}
.legend,
.checked-at,
.volumes,
.node-state,
.times,
.time-span,
.chart-title {
  color: var(--muted);
  font-size: 13px;
}
.legend {
  margin: -4px 3px 0;
}
.time-span {
  font-size: 12px;
  font-weight: 400;
}
.instrument,
.node-state {
  padding: 0 var(--pad) var(--pad);
}
h3 {
  margin: 0 0 10px;
  line-height: 1.3;
  font-size: 14px;
  letter-spacing: 0;
  font-weight: 500;
  overflow-wrap: anywhere;
  .q-icon {
    color: #63dcb9;
  }
}
.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px;
}
.chart-device {
  position: absolute;
  clip-path: inset(50%);
  width: 1px;
  height: 1px;
  overflow: hidden;
  white-space: nowrap;
}
.chart {
  background: #ffffff08;
  border-radius: 12px;
  padding: 11px 12px;
  min-width: 0;
  overflow-wrap: anywhere;
  strong {
    display: block;
    margin-top: 2px;
    font-size: 17px;
    font-weight: 600;
  }
  svg {
    display: block;
    margin-top: 9px;
    width: 100%;
    height: 46px;
    color: var(--accent);
  }
}
.check,
.disk {
  padding: 13px var(--pad);
  border-top: 1px solid var(--admin-line);
}
.check > div {
  min-width: 0;
  flex: 1 1 118px;
}
.service-state {
  font-size: 13px;
  gap: 5px;
}
.checked-at {
  font-size: 12px;
}
.disk .q-linear-progress {
  margin: 8px 0;
}
@container admin-config (max-width: 830px) {
  .columns {
    grid-template-columns: minmax(0, 1fr);
  }
}
@container admin-config (max-width: 540px) {
  .monitor-tools .q-field {
    width: 100%;
  }
}
@container panel (max-width: 430px) {
  .chart {
    padding: 10px;
    strong {
      font-size: 14px;
    }
    svg {
      height: 36px;
    }
  }
  .time-span {
    font-size: 11px;
  }
}
@container panel (max-width: 345px) {
  .time-span {
    display: none;
  }
  .chart {
    padding: 8px;
  }
}
</style>
