<template>
  <q-expansion-item
    class="hours"
    icon="mdi-calendar-clock"
    :label="t('access.hours')"
    :caption="
      entries?.length ? t('access.hoursCount', { count: entries.length }) : t('access.noHours')
    "
  >
    <div class="q-pa-md">
      <p class="text-caption text-grey-5">{{ t('access.hoursHint') }}</p>
      <div v-for="(row, i) in entries" :key="i" class="window">
        <q-select
          v-model="row.day_of_week"
          :options="days"
          :label="t('access.dayName')"
          :disable="busy"
          outlined
          dense
          emit-value
          map-options
        />
        <q-select
          v-model="row.start_hour"
          :options="hours.slice(0, row.end_hour)"
          :label="t('access.start')"
          :disable="busy"
          dense
          outlined
          :option-label="hour"
        />
        <q-select
          v-model="row.end_hour"
          :options="hours.slice(row.start_hour + 1)"
          :label="t('access.end')"
          :disable="busy"
          dense
          outlined
          :option-label="hour"
        />
        <q-btn
          round
          flat
          icon="mdi-close"
          :aria-label="t('access.removeWindow')"
          :disable="busy"
          @click="remove(i)"
        />
      </div>
      <q-btn
        flat
        no-caps
        icon="mdi-plus"
        color="primary"
        :label="t('access.addWindow')"
        :disable="busy || entries?.length >= 168"
        @click="add"
      />
    </div>
  </q-expansion-item>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { loginDays, dayOptions, hour } from 'src/shared/utils/libraryAccess'

defineProps({ busy: Boolean })
const entries = defineModel({ type: Array })
const { t, locale } = useI18n()
const hours = Array.from({ length: 25 }, (_, i) => i)
const days = computed(() =>
  dayOptions(locale.value).map(({ label, value }) => ({ label, value: loginDays[value] })),
)
function add() {
  const list = entries.value || []
  const day =
    loginDays.find((key) => !list.some((item) => item.day_of_week === key)) || loginDays[0]
  entries.value = [...list, { day_of_week: day, start_hour: 0, end_hour: 24 }]
}
function remove(index) {
  const remaining = entries.value.filter((_, i) => i !== index)
  entries.value = remaining.length ? remaining : null
}
</script>
<style scoped>
.hours {
  border: 1px solid #ffffff1a;
  border-radius: 12px;
  overflow: hidden;
}
.window {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr)) auto;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.hours :deep(.q-expansion-item__content) {
  container-type: inline-size;
}
@container (max-width:420px) {
  .window {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto;
  }
  .window > :first-child {
    grid-column: span 2;
  }
  .window > button {
    grid-column: 3;
    grid-row: 1;
  }
}
</style>
