<template>
  <div class="clock">
    <q-toggle
      v-if="individual"
      :label="t('access.overrideTime')"
      :model-value="!!modelValue"
      :disable="busy"
      @update:model-value="emit('update:modelValue', $event ? newClock() : null)"
    />
    <template v-if="!individual || modelValue">
      <h4>{{ t('access.timeLabel') }}</h4>
      <p>{{ t('access.emptyTime') }}</p>
      <q-input
        v-if="windows.length || budgets.length"
        :model-value="modelValue.timezone"
        :label="t('access.zone')"
        dense
        outlined
        hide-bottom-space
        :rules="[(value) => validZone(value) || t('access.invalid')]"
        :disable="busy"
        @update:model-value="change({ timezone: $event })"
      />
      <div v-for="(w, i) in windows" :key="'w' + i" class="rule">
        <q-select
          :model-value="w.days"
          multiple
          emit-value
          map-options
          dense
          outlined
          :options="days"
          :label="t('access.days')"
          :disable="busy"
          hide-bottom-space
          :rules="[(v) => !!v?.length || t('access.invalid')]"
          @update:model-value="modify('windows', i, { days: $event.sort() })"
        />
        <div class="line">
          <q-input
            v-for="key in ['start', 'end']"
            :key="key"
            :label="t('access.' + key)"
            :model-value="w[key]"
            outlined
            dense
            mask="##:##"
            inputmode="numeric"
            placeholder="00:00"
            :disable="busy"
            hide-bottom-space
            :rules="[(v) => validTime(key, v, w)]"
            @update:model-value="modify('windows', i, { [key]: $event })"
          />
          <q-btn
            dense
            flat
            round
            icon="mdi-close"
            :aria-label="t('access.removeRule')"
            :disable="busy"
            @click="modify('windows', i)"
          />
        </div>
      </div>
      <q-btn
        v-if="windows.length < 28"
        class="new"
        flat
        no-caps
        icon="mdi-clock-plus-outline"
        :label="t('access.addWindow')"
        :disable="busy"
        @click="
          change({
            windows: [...windows, { days: [0, 1, 2, 3, 4, 5, 6], start: '19:00', end: '21:00' }],
          })
        "
      />
      <div v-for="(b, i) in budgets" :key="'b' + i" class="rule">
        <div class="line">
          <q-select
            :model-value="b.period"
            outlined
            dense
            emit-value
            map-options
            :options="periods"
            :label="t('access.period')"
            :disable="busy"
            hide-bottom-space
            :rules="[() => unique(b)]"
            @update:model-value="
              modify('budgets', i, {
                period: $event,
                period_minutes: $event === 'rolling' ? 1440 : null,
              })
            "
          />
          <q-btn
            dense
            flat
            round
            icon="mdi-close"
            :aria-label="t('access.removeRule')"
            :disable="busy"
            @click="modify('budgets', i)"
          />
        </div>
        <q-input
          v-if="b.period === 'rolling'"
          :model-value="b.period_minutes"
          type="number"
          outlined
          dense
          :min="2"
          :max="periodMax.rolling"
          :label="t('access.length')"
          hide-bottom-space
          :disable="busy"
          :rules="[(v) => validAmount(v, 2, periodMax.rolling)]"
          @update:model-value="modify('budgets', i, { period_minutes: Number($event) })"
        />
        <q-input
          :model-value="b.minutes"
          type="number"
          outlined
          dense
          :min="1"
          :max="b.period_minutes || periodMax[b.period]"
          :label="t('access.budget')"
          hide-bottom-space
          :disable="busy"
          :rules="[(v) => validAmount(v, 1, b.period_minutes || periodMax[b.period])]"
          @update:model-value="modify('budgets', i, { minutes: Number($event) })"
        />
      </div>
      <q-btn
        v-if="budgets.length < 8"
        class="new"
        no-caps
        flat
        icon="mdi-timer-plus-outline"
        :label="t('access.addBudget')"
        :disable="busy"
        @click="addBudget"
      />
    </template>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { newClock, periodMax, dayOptions, validZone } from 'src/shared/utils/libraryAccess'
const props = defineProps({
  modelValue: { type: Object, default: null },
  individual: Boolean,
  busy: Boolean,
})
const emit = defineEmits(['update:modelValue'])
const { t, locale } = useI18n()
const windows = computed(() => props.modelValue?.windows || [])
const budgets = computed(() => props.modelValue?.budgets || [])
const days = computed(() => dayOptions(locale.value))
const periods = computed(() =>
  Object.keys(periodMax).map((value) => ({ value, label: t('access.' + value) })),
)
function validTime(key, value, window) {
  if (value && window.start === window.end) return t('access.sameTime')
  return (
    (key === 'end' && value === '24:00') ||
    /^([01]\d|2[0-3]):[0-5]\d$/.test(value) ||
    t('access.invalid')
  )
}
function validAmount(value, min, max) {
  return (Number.isInteger(Number(value)) && value >= min && value <= max) || t('access.invalid')
}
function unique(b) {
  return (
    budgets.value.filter((v) => v.period === b.period && v.period_minutes === b.period_minutes)
      .length === 1 || t('access.uniquePeriod')
  )
}
function change(data) {
  const clock = { ...newClock(), ...props.modelValue, ...data }
  emit(
    'update:modelValue',
    props.individual || clock.windows.length || clock.budgets.length ? clock : null,
  )
}
function modify(key, index, data) {
  const list = [...props.modelValue[key]]
  if (data) list[index] = { ...list[index], ...data }
  else list.splice(index, 1)
  change({ [key]: list })
}
function addBudget() {
  const period =
    ['week', 'day', 'month'].find((p) => budgets.value.every((b) => b.period !== p)) || 'rolling'
  change({
    budgets: [
      ...budgets.value,
      {
        period,
        minutes: period === 'week' ? 180 : 60,
        period_minutes: period === 'rolling' ? 1440 : null,
      },
    ],
  })
}
</script>
<style scoped>
.clock,
.rule {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
}
.rule {
  padding: 10px;
  border-radius: 12px;
  background: #ffffff08;
}
.line {
  display: flex;
  align-items: start;
  gap: 8px;
  min-width: 0;
}
.line :deep(.q-field) {
  flex: 1;
  min-width: 0;
}
.clock h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
}
.clock p {
  font-size: 12px;
  color: #aab1bb;
  margin: 0;
}
.new {
  justify-self: start;
  margin-left: -8px;
}
</style>
