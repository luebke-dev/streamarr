<template>
  <div class="statistics" :aria-busy="loading">
    <div class="filters">
      <div class="period" role="group" :aria-label="t('statistics.period')">
        <button
          v-for="n in [7, 30, 90, 365]"
          :key="n"
          type="button"
          :aria-pressed="days === n"
          @click="days = n"
        >
          {{ t('statistics.days', { count: n }) }}
        </button>
      </div>
      <div class="legend" role="group" :aria-label="t('statistics.library')">
        <button
          v-for="option in choices"
          :key="option.value"
          type="button"
          :aria-pressed="library === option.value"
          @click="library = option.value"
        >
          <i v-if="option.value" :style="{ backgroundColor: libraryColor(option.value) }" />
          {{ option.label }}
        </button>
      </div>
    </div>
    <p v-if="error" class="warning" role="alert">
      <q-icon name="mdi-alert-circle-outline" /> {{ t('statistics.error') }}
    </p>
    <div
      v-if="!report && loading"
      class="charts"
      role="status"
      :aria-label="t('statistics.loading')"
    >
      <q-skeleton v-for="n in 4" :key="n" dark height="183px" />
    </div>
    <div v-else-if="report && !report.plays" class="panel empty">
      <q-icon name="mdi-chart-timeline-variant" size="38px" />
      <h2>{{ t('statistics.empty') }}</h2>
      <p class="hint">{{ t('statistics.anotherPeriod') }}</p>
    </div>
    <template v-else-if="report">
      <dl class="kpis" :style="{ '--columns': metrics.length }">
        <div v-for="stat in metrics" :key="stat.key">
          <dt>{{ t('statistics.' + stat.key) }}</dt>
          <dd>{{ stat.value }}</dd>
        </div>
      </dl>
      <div class="charts">
        <ActivityCharts :key="library + days" v-model="measure" :report="report" />
        <DistributionChart
          :title="t('statistics.libraries')"
          :items="media"
          :total="report[measure]"
        />
        <DistributionChart :title="t('statistics.popular')" :items="rankings" ranked />
        <DistributionChart
          v-if="server && accounts.length"
          :title="t('statistics.accounts')"
          :items="accounts"
          ranked
        />
      </div>
      <DeliveryCharts :report="report" />
    </template>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import ActivityCharts from './ActivityCharts.vue'
import DeliveryCharts from './DeliveryCharts.vue'
import DistributionChart from './DistributionChart.vue'
import { libraries, libraryColor } from 'src/shared/utils/libraryColors'
import { fetchStatistics, libraryParts, usageTime } from './report'

const props = defineProps({ server: Boolean, userGuid: { type: String, default: '' } })
const { t, locale } = useI18n()
const days = ref(30)
const library = ref('')
const measure = ref('plays')
const libName = (value) => t('statistics.media.' + (value || 'all'))
const choices = computed(() =>
  ['', ...libraries].map((value) => ({ value, label: libName(value) })),
)
const {
  data: report,
  error,
  loading,
  refresh,
} = useAsyncResource(() => fetchStatistics({ ...props, days: days.value, library: library.value }))
watch([days, library, () => props.server, () => props.userGuid], () => {
  report.value = null
  void refresh()
})
usePageRefresh(refresh, 60000, { immediate: true, enabled: () => !loading.value })
watch(report, (data) => {
  if (data && !data.seconds) measure.value = 'plays'
})
const time = (s) => usageTime(s, locale.value)
const count = (n) => t('statistics.playCount', n)
const reach = (n) => t('statistics.userCount', n)
const metrics = computed(() => {
  const data = report.value
  return [
    'seconds',
    'plays',
    'titles',
    'completed',
    'active_days',
    ...(props.server ? ['users'] : []),
    'peak',
  ].map((key) => {
    const value = key === 'seconds' ? time(data.seconds) : data[key].toLocaleString(locale.value)
    return { key, value: !data.measured_plays && ['seconds', 'peak'].includes(key) ? '—' : value }
  })
})
const percent = computed(
  () =>
    new Intl.NumberFormat(locale.value, {
      style: 'percent',
      maximumFractionDigits: 1,
    }),
)
const media = computed(() =>
  Object.entries(report.value.libraries)
    .map(([key, row]) => ({
      key,
      label: libName(key),
      library: key,
      value: row[measure.value],
      summary: measure.value === 'plays' ? count(row.plays) : time(row.seconds),
      info: [
        measure.value === 'seconds' ? count(row.plays) : row.seconds && time(row.seconds),
        percent.value.format(row[measure.value] / Math.max(1, report.value[measure.value])),
      ]
        .filter(Boolean)
        .join(' · '),
    }))
    .sort((a, b) => b.value - a.value),
)
const rankings = computed(() =>
  report.value.popular.map((row) => ({
    key: row.guid,
    label: row.name,
    library: row.library,
    value: props.server ? row.viewers : row.plays,
    summary: props.server ? reach(row.viewers) : count(row.plays),
    info: [
      libName(row.library),
      props.server ? count(row.plays) : '',
      row.seconds ? time(row.seconds) : '',
    ]
      .filter(Boolean)
      .join(' · '),
  })),
)
const accounts = computed(() =>
  (report.value.top_users || []).map((row) => ({
    key: row.guid,
    label: row.name,
    value: report.value.seconds ? row.seconds : row.plays,
    parts: libraryParts(row.libraries, report.value.seconds ? 'seconds' : 'plays'),
    measure: report.value.seconds ? 'seconds' : 'plays',
    summary: report.value.seconds ? time(row.seconds) : count(row.plays),
    info: report.value.seconds ? count(row.plays) : '',
    to: '/admin/users/' + row.guid,
  })),
)
</script>

<style scoped>
.statistics {
  container: stats / inline-size;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 20px;
  --line: #ffffff19;
  --dim: #acb2bd;
  --accent: var(--streamarr-primary-ink, #85c1ff);
  color: #fafafa;
}
.filters,
.statistics :deep(.heading) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.legend button {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 5px 9px;
  background: transparent;
  font: inherit;
  font-size: 13px;
  border: 1px solid transparent;
  border-radius: 30px;
  cursor: pointer;
  color: #d3d6dc;
}
.legend button:hover,
.legend button[aria-pressed='true'] {
  background: #ffffff10;
  color: white;
  border-color: #ffffff38;
}
.legend i {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  box-shadow: inset 0 0 0 1px #ffffff38;
}
.period {
  display: flex;
  align-items: center;
  border-bottom: 1px solid var(--line);
  gap: clamp(16px, 3cqw, 34px);
}
.period button {
  padding: 10px 0;
  background: none;
  color: var(--dim);
  font: inherit;
  font-weight: 600;
  cursor: pointer;
  border: none;
  border-bottom: 2px solid transparent;
  white-space: nowrap;
  font-size: 14px;
}
.period button[aria-pressed='true'] {
  color: white;
  border-color: var(--accent);
}
.statistics :deep(:focus-visible) {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}
.kpis {
  display: grid;
  grid-template-columns: repeat(var(--columns), minmax(0, 1fr));
  gap: 16px;
  margin: 2px 0 0;
}
.kpis div {
  min-width: 0;
}
.kpis dt {
  color: var(--dim);
  font-size: 13px;
  font-weight: 500;
  line-height: 1.35;
}
.kpis dd {
  font-size: clamp(21px, 2.4cqw, 31px);
  letter-spacing: -0.03em;
  font-weight: 700;
  margin: 4px 0 0;
  line-height: 1.3;
  font-variant-numeric: tabular-nums;
}
.kpis div:first-child dd {
  color: var(--accent);
  font-size: clamp(19px, 2cqw, 26px);
}
.statistics :deep(.charts) {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  align-items: start;
}
.statistics :deep(.charts :is(.trend, .heat)) {
  align-self: stretch;
}
.statistics :deep(.charts :last-child:nth-child(odd):is(.panel)) {
  grid-column: 1/-1;
}
.statistics :deep(.panel) {
  border-radius: 16px;
  border: 1px solid var(--line);
  background: #101113;
  padding: clamp(14px, 2.1cqw, 24px);
  min-width: 0;
}
.statistics :deep(h2) {
  font-size: 17px;
  font-weight: 650;
  line-height: 1.35;
  margin: 0;
  letter-spacing: -0.2px;
}
.statistics :deep(.hint) {
  font-size: 13px;
  color: var(--dim);
  line-height: 1.6;
}
.empty {
  text-align: center;
}
.empty .q-icon {
  color: var(--accent);
  margin-bottom: 14px;
}
.warning {
  margin: 0;
  color: #ffca80;
}
@container stats (max-width:980px) {
  .kpis {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@container stats (max-width:780px) {
  .statistics :deep(.charts) {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
}
@container stats (max-width:555px) {
  .filters {
    gap: 16px;
  }
  .period {
    gap: 6px;
    justify-content: space-between;
    flex: 1 0 100%;
  }
  .legend button {
    font-size: 12px;
    padding-inline: 8px;
  }
  .period button {
    font-size: clamp(11px, 3.8cqw, 14px);
  }
  .kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px 16px;
  }
  .kpis dt {
    font-size: 12px;
  }
  .statistics :deep(h2) {
    font-size: 16px;
  }
}
</style>
