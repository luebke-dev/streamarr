<template>
  <div v-if="report.seconds" class="technology">
    <div class="heading">
      <h2>{{ t('statistics.delivery') }}</h2>
      <q-select
        v-model="connection"
        dense
        outlined
        dark
        options-dense
        emit-value
        map-options
        :label="t('statistics.connection')"
        :options="options"
        class="selector"
      />
    </div>
    <p class="hint">
      {{ t('statistics.known', { measured: report.measured_plays, total: report.plays }) }}
    </p>
    <div class="charts">
      <DistributionChart
        v-if="connection === 'all'"
        :title="t('statistics.connection')"
        :items="routes"
        :total="report.seconds"
      />
      <DistributionChart
        v-for="group in groups"
        :key="group.key"
        :title="group.title"
        :items="group.items"
        :total="current.seconds"
      >
        <small>{{ time(group.duration) }}</small>
      </DistributionChart>
      <p v-if="!groups.length && connection !== 'all'" class="hint">{{ t('statistics.noTech') }}</p>
    </div>
  </div>
  <p v-else class="hint">{{ t('statistics.noTime') }}</p>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import DistributionChart from './DistributionChart.vue'
import { libraryParts, usageTime } from './report'

const props = defineProps({ report: { type: Object, required: true } })
const { t, locale } = useI18n()
const connection = ref('all')
const time = (s) => usageTime(s, locale.value)
const name = (v) => t('statistics.values.' + v)
const dimensions = [
  'method',
  'client',
  'display_resolution',
  'stream_resolution',
  'video_codec',
  'audio_codec',
  'network',
]
const options = computed(() =>
  props.report.delivery.map(({ connection: value }) => ({ value, label: name(value) })),
)
const current = computed(
  () =>
    props.report.delivery.find((d) => d.connection === connection.value) ||
    props.report.delivery[0],
)
watch(options, (items) => {
  if (!items.some((i) => i.value === connection.value)) connection.value = 'all'
})
const format = computed(
  () => new Intl.NumberFormat(locale.value, { style: 'percent', maximumFractionDigits: 1 }),
)
function item(key, row, label, total) {
  return {
    key,
    value: row.seconds,
    label,
    parts: libraryParts(row.library_seconds),
    measure: 'seconds',
    summary: time(row.seconds),
    info: format.value.format(row.seconds / Math.max(1, total)),
  }
}
const routes = computed(() =>
  props.report.delivery
    .filter((d) => d.connection !== 'all')
    .map((d) => item(d.connection, d, name(d.connection), props.report.seconds))
    .sort((a, b) => b.value - a.value),
)
function label(key, value) {
  if (key.endsWith('_resolution')) return value.replace('x', ' × ')
  if (key.endsWith('_codec')) return value.toUpperCase()
  return name(value)
}
const groups = computed(() =>
  dimensions.flatMap((key) => {
    const data = current.value?.dimensions[key]
    if (!data?.length) return []
    const items = data.map((d) => item(d.value, d, label(key, d.value), current.value.seconds))
    return [
      {
        key,
        title: t('statistics.dimensions.' + key),
        items,
        duration: items.reduce((sum, d) => sum + d.value, 0),
      },
    ]
  }),
)
</script>
<style scoped>
.technology {
  margin-top: 10px;
}
.selector {
  min-width: min(100%, 190px);
}
.hint {
  margin: 8px 0 16px;
}
small {
  font-size: 12px;
  color: var(--dim);
}
</style>
