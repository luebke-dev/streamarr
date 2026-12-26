<template>
  <section class="panel trend">
    <div class="heading">
      <h2>{{ t('statistics.timeline') }}</h2>
      <div v-if="report.seconds" class="switch" role="group" :aria-label="t('statistics.timeline')">
        <button
          v-for="name in ['plays', 'seconds']"
          :key="name"
          type="button"
          :aria-pressed="measure === name"
          @click="measure = name"
        >
          {{ t('statistics.' + name) }}
        </button>
      </div>
    </div>
    <div class="insight">
      <strong>{{ active.label }}</strong> · {{ t('statistics.playCount', active.plays) }} ·
      {{ time(active.seconds) }}
    </div>
    <div
      class="bars"
      role="slider"
      tabindex="0"
      :aria-label="t('statistics.timeline')"
      :aria-valuemin="1"
      :aria-valuemax="buckets.length"
      :aria-valuenow="selected + 1"
      :aria-valuetext="timelineLabel"
      @keydown.right.prevent="move(1)"
      @keydown.left.prevent="move(-1)"
      @keydown.up.prevent="move(1)"
      @keydown.down.prevent="move(-1)"
      @keydown.home.prevent="selected = 0"
      @keydown.end.prevent="selected = buckets.length - 1"
    >
      <div
        v-for="(bucket, i) in buckets"
        :key="i"
        :class="{ selected: selected === i }"
        @pointerenter="selected = i"
        @click="selected = i"
      >
        <LibraryBar
          :parts="stacks[i]"
          :style="{
            height: bucket[measure] ? Math.max(2, intensity(bucket[measure], peak)) + '%' : '0',
          }"
        />
      </div>
    </div>
    <div class="axis">
      <span>{{ buckets[0].tick }}</span><span>{{
        buckets[Math.floor((buckets.length - 1) / 2)].tick
      }}</span
      ><span>{{ buckets[buckets.length - 1].tick }}</span>
    </div>
    <ActivityValues :parts="stacks[selected]" :measure="measure" :label="active.label" />
  </section>
  <section class="panel heat">
    <div class="heading">
      <h2>{{ t('statistics.when') }}</h2>
      <span class="zone">{{ report.timezone }}</span>
    </div>
    <div class="insight">
      <strong>{{ weekdays[row] }} · {{ hour(col) }}</strong> ·
      {{ t('statistics.playCount', report.activity[row][col]) }}
    </div>
    <div
      class="heatmap"
      tabindex="0"
      role="slider"
      :aria-label="t('statistics.when')"
      :aria-valuemin="1"
      :aria-valuemax="168"
      :aria-valuenow="cell + 1"
      :aria-valuetext="heatLabel"
      @keydown.right.prevent="step(1)"
      @keydown.left.prevent="step(-1)"
      @keydown.up.prevent="step(-24)"
      @keydown.down.prevent="step(24)"
      @keydown.home.prevent="cell = 0"
      @keydown.end.prevent="cell = 167"
    >
      <div v-for="(line, d) in report.activity" :key="d" class="weekday">
        <span>{{ weekdays[d] }}</span>
        <div
          v-for="(n, h) in line"
          :key="h"
          :class="{ marked: d === row && h === col }"
          @pointerenter="cell = d * 24 + h"
          @click="cell = d * 24 + h"
        >
          <LibraryBar
            v-if="n"
            :parts="heat[d][h]"
            :style="{ opacity: 0.22 + 0.78 * Math.sqrt(n / busiest) }"
          />
        </div>
      </div>
    </div>
    <div class="axis heat-axis">
      <span v-for="n in [0, 6, 12, 18, 23]" :key="n">{{ hour(n) }}</span>
    </div>
    <ActivityValues :parts="heat[row][col]" measure="plays" :label="heatLabel" />
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { libraries } from 'src/shared/utils/libraryColors'
import { describeParts, intensity, libraryParts, timelineGroups, usageTime } from './report'
import ActivityValues from './ActivityValues.vue'
import LibraryBar from './LibraryBar.vue'

const props = defineProps({ report: { type: Object, required: true } })
const { t, locale } = useI18n()
const measure = defineModel({ type: String, required: true })
const buckets = computed(() => timelineGroups(props.report.timeline, locale.value))
const stacks = computed(() =>
  buckets.value.map((bucket) => libraryParts(bucket.libraries, measure.value)),
)
const peak = computed(() => Math.max(...buckets.value.map((b) => b[measure.value])))
const selected = ref(0)
const active = computed(() => buckets.value[selected.value])
const time = (s) => usageTime(s, locale.value)
const timelineLabel = computed(() =>
  [
    active.value.label,
    measure.value === 'seconds'
      ? time(active.value.seconds)
      : t('statistics.playCount', active.value.plays),
    ...describeParts(stacks.value[selected.value], measure.value, t, locale.value),
  ].join(', '),
)
const move = (offset) => {
  selected.value = Math.max(0, Math.min(buckets.value.length - 1, selected.value + offset))
}
watch(
  () => [props.report.timeline[0].date, props.report.timeline.length],
  ([start, len], old) => {
    if (!old || start !== old[0] || len !== old[1]) {
      selected.value = Math.max(
        0,
        buckets.value.findLastIndex((b) => b.plays || b.seconds),
      )
    }
  },
  { immediate: true },
)

const weekdays = computed(() => {
  const format = new Intl.DateTimeFormat(locale.value, { weekday: 'short', timeZone: 'UTC' })
  return Array.from({ length: 7 }, (_, i) => format.format(Date.UTC(2024, 0, i + 1)))
})
const hour = (n) => String(n).padStart(2, '0') + ':00'
const flat = computed(() => props.report.activity.flat())
const busiest = computed(() => Math.max(...flat.value))
const cell = ref(flat.value.indexOf(busiest.value))
const row = computed(() => Math.floor(cell.value / 24))
const col = computed(() => cell.value % 24)
const heat = computed(() =>
  props.report.activity.map((line, d) =>
    line.map((n, h) => {
      if (!n) return []
      return libraries
        .map((key) => ({ key, value: props.report.activity_by_library?.[key]?.[d]?.[h] }))
        .filter((part) => part.value)
    }),
  ),
)
const heatLabel = computed(() =>
  [
    weekdays.value[row.value],
    hour(col.value),
    t('statistics.playCount', props.report.activity[row.value][col.value]),
    ...describeParts(heat.value[row.value][col.value], 'plays', t, locale.value),
  ].join(', '),
)
function step(amount) {
  cell.value = Math.max(0, Math.min(167, cell.value + amount))
}
</script>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.insight,
.zone,
.axis,
.weekday > span {
  font-size: 12px;
  color: var(--dim);
  font-variant-numeric: tabular-nums;
}
.insight strong {
  color: #f5f6fa;
  font-weight: 600;
}
.axis {
  display: flex;
  justify-content: space-between;
}
.heading {
  min-height: 33px;
}
.switch {
  display: inline-flex;
  background: #090a0d;
  border-radius: 20px;
  padding: 3px;
}
.switch button {
  border: none;
  background: none;
  cursor: pointer;
  color: var(--dim);
  padding: 6px 12px;
  font: inherit;
  font-weight: 600;
  font-size: 12px;
  border-radius: 20px;
}
.switch button[aria-pressed='true'] {
  background: #ffffff1a;
  color: white;
}
.bars,
.heatmap {
  min-height: 157px;
  flex: 1;
  cursor: pointer;
}
.bars {
  display: flex;
  align-items: stretch;
  background: repeating-linear-gradient(to top, #ffffff12 0 1px, transparent 1px 25%);
  border-bottom: 1px solid var(--line);
}
.bars > div {
  flex: 1;
  display: flex;
  align-items: end;
  justify-content: center;
  padding-inline: 1px;
}
.bars .library-bar {
  flex-direction: column-reverse;
  opacity: 0.78;
  width: 83%;
  max-width: 38px;
  border-radius: 4px 4px 0 0;
}
.bars .selected {
  background: #ffffff08;
}
.bars .selected .library-bar {
  opacity: 1;
}
.heatmap {
  display: grid;
  grid-template-rows: repeat(7, 1fr);
  gap: 3px;
}
.weekday {
  display: grid;
  grid-template-columns: 30px repeat(24, minmax(0, 1fr));
  gap: clamp(2px, 0.3vw, 4px);
}
.weekday > span {
  align-self: center;
}
.weekday > div {
  border-radius: 3px;
  background: #ffffff0b;
}
.marked {
  outline: 1px solid white;
  outline-offset: 1px;
}
.heat-axis {
  padding-left: 30px;
  font-size: 11px;
}
@container stats (max-width:450px) {
  .switch button {
    padding-inline: 8px;
  }
  .weekday {
    gap: 2px;
    grid-template-columns: 23px repeat(24, minmax(0, 1fr));
  }
  .weekday > span {
    font-size: 10px;
  }
  .heat-axis {
    padding-left: 23px;
  }
}
</style>
