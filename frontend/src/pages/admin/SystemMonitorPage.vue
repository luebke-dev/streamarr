<template>
  <q-page class="monitor">
    <header>
      <div>
        <h1>{{ tr('title') }}</h1>
        <div class="text-grey-5">
          {{ latest ? tr('sample', { time: time(latest.at) }) : tr('waiting') }}
        </div>
      </div>
      <q-btn
        round
        flat
        icon="mdi-refresh"
        :aria-label="t('sessionsPage.refresh')"
        :loading="loading"
        @click="load"
      />
    </header>
    <div v-if="error || stale" role="alert" class="text-warning q-my-md">
      {{ tr(error ? 'unavailable' : 'stale') }}
    </div>
    <q-skeleton v-if="!snapshot && !error" height="180px" />
    <div v-if="snapshot" class="columns">
      <main>
        <header>
          <h2>{{ tr('resources') }}</h2>
          <span v-if="history.length > 1" class="text-grey-5"
            >{{ time(history[0].at) }} – {{ time(latest.at) }}</span
          >
        </header>
        <div class="charts">
          <article
            v-for="card in charts"
            :key="card.key"
            class="admin-card chart"
            :style="{ '--accent': card.color }"
          >
            <div class="text-grey-4 ellipsis" :title="card.title">{{ card.title }}</div>
            <strong>{{ card.value }}</strong>
            <svg viewBox="0 0 240 52" preserveAspectRatio="none" aria-hidden="true">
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
        <p class="text-grey-5 q-mt-sm">{{ tr('scope') }}</p>
        <h2>{{ tr('storage') }}</h2>
        <div class="admin-card q-pa-md">
          <div v-if="!disks.length" class="text-grey-5">{{ tr('waiting') }}</div>
          <div v-for="disk in disks" :key="disk.id" class="disk">
            <header>
              <span>{{ disk.name }}</span>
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
                /></svg
              ><span>{{ Math.round(disk.percent * 100) }} %</span
              ><span>{{ formatFileSize(disk.used) }} / {{ formatFileSize(disk.total) }}</span>
            </header>
            <q-linear-progress
              rounded
              size="5px"
              :value="disk.percent"
              :color="disk.percent >= 0.9 ? 'warning' : 'teal-4'"
            />
          </div>
        </div>
      </main>
      <aside>
        <h2>{{ tr('services') }}</h2>
        <div class="admin-card q-px-md">
          <div v-for="row in checks" :key="row.name" class="check">
            <div>
              {{ row.name }}
              <div v-if="row.at" class="text-caption text-grey-5">
                {{ new Date(row.at * 1000).toLocaleString() }}
              </div>
            </div>
            <span :class="row.ok == null ? 'text-grey-5' : row.ok ? 'text-teal-4' : 'text-warning'">
              <q-icon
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
        </div>
        <p class="text-grey-5 q-mt-sm">{{ tr('passive') }}</p>
        <router-link class="text-teal-4" to="/admin/tasks"
          >{{ t('adminMenu.tasks') }} →</router-link
        >
      </aside>
    </div>
  </q-page>
</template>
<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useInterval } from 'src/composables/useInterval'
import { formatFileSize, formatSpeed } from 'src/composables/useMediaFormatters'
import { getSystemMonitor } from 'src/services/systemAdminService'
const { t, te } = useI18n()
const tr = (key, values) => t('systemMonitor.' + key, values || {})
const time = (ts) => new Date(ts * 1000).toLocaleTimeString()
const snapshot = ref(null),
  loading = ref(false),
  error = ref(false)
const history = computed(() => snapshot.value?.history || [])
const latest = computed(() => history.value.at(-1))
const stale = computed(
  () => latest.value && snapshot.value.at - latest.value.at > snapshot.value.interval * 3,
)
async function load() {
  if (loading.value || document.hidden) return
  loading.value = true
  try {
    snapshot.value = await getSystemMonitor()
    error.value = false
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
}
useInterval(load, 15000, { immediate: true, runImmediately: true })
const checks = computed(() => {
  const s = snapshot.value
  const result = Object.entries(s.checks).map(([key, ok]) => ({
    name: tr(key),
    ok: error.value ? null : ok,
  }))
  for (const key of ['downloaders', 'indexers']) {
    if (!s[key]) result.push({ name: tr(key), ok: null })
    else
      for (const row of s[key])
        result.push({ ...row, name: tr(key) + ' · ' + row.name, ok: error.value ? null : row.ok })
  }
  return result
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
    percent: value.total ? value.used / value.total : 0,
  })),
)
const charts = computed(() => {
  const cards = []
  function add(key, title, get, color, format = (v) => Math.round(v) + ' %', max = 100) {
    const values = history.value.map(get)
    const line = series(values, max)
    cards.push({
      key,
      title,
      color,
      line,
      value: Number.isFinite(values.at(-1)) ? format(values.at(-1)) : '–',
    })
  }
  if (!latest.value) return cards
  const usage = (used, total) => formatFileSize(used) + ' / ' + formatFileSize(total)
  const ratio = (used, total) => (total && used != null ? (used / total) * 100 : null)
  add('cpu', 'CPU', (s) => s.cpu, '#71baff')
  add(
    'ram',
    'RAM',
    (s) => ratio(s.ram_used, s.ram_total),
    '#b097ff',
    () => usage(latest.value.ram_used, latest.value.ram_total),
  )
  latest.value.gpus.forEach((gpu, i) => {
    const get = (s) => (s.gpus[i]?.name === gpu.name ? s.gpus[i] : {})
    add('gpu' + i, gpu.name, (s) => get(s).busy, '#56e0bc')
    add(
      'vram' + i,
      'VRAM · ' + gpu.name,
      (s) => ratio(get(s).used, get(s).total),
      '#fbb46c',
      () => usage(gpu.used, gpu.total),
    )
  })
  for (const key of ['rx_bps', 'tx_bps'])
    add(
      key,
      tr(key),
      (s) => s[key],
      '#79c9ec',
      (v) => (v ? formatSpeed(v) : '0 B/s'),
      null,
    )
  return cards
})
</script>
<style scoped>
.monitor {
  max-width: 1450px;
  margin: auto;
  padding: clamp(14px, 3vw, 34px);
  font-variant-numeric: tabular-nums;
}
header,
.check {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
h1,
h2 {
  font-weight: 600;
  line-height: 1.3;
  letter-spacing: -0.02em;
}
h1 {
  font-size: 26px;
  margin: 0 0 6px;
}
h2 {
  font-size: 18px;
  margin: 18px 0 12px;
}
.columns {
  display: grid;
  grid-template-columns: minmax(0, 1.8fr) minmax(290px, 1fr);
  gap: 22px;
}
.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.chart {
  padding: 15px;
  min-width: 0;
}
.chart strong {
  display: block;
  margin: 6px 0;
  font-size: clamp(16px, 1.5vw, 22px);
}
.chart svg {
  display: block;
  width: 100%;
  height: 52px;
  color: var(--accent);
}
.check {
  padding: 13px 0;
  overflow-wrap: anywhere;
}
.check + .check {
  border-top: 1px solid #ffffff14;
}
.disk + .disk {
  margin-top: 16px;
}
.disk header {
  margin-bottom: 6px;
}
aside,
main {
  min-width: 0;
}
@media (max-width: 850px) {
  .columns {
    grid-template-columns: 1fr;
    gap: 4px;
  }
}
@media (max-width: 470px) {
  .charts {
    gap: 7px;
  }
  .chart {
    padding: 10px;
  }
  .chart strong {
    font-size: 14px;
  }
  .chart svg {
    height: 36px;
  }
}
</style>
