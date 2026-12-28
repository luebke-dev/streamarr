<template>
  <div v-if="rows.length || error" class="reviews q-mb-md">
    <h3 class="text-subtitle1 q-my-none">{{ t('access.inbox') }}</h3>
    <p v-if="error" class="text-warning" role="alert">{{ t('access.failed') }}</p>
    <EntryCard
      v-for="row in rows"
      :key="row.guid"
      :label="name(row)"
      :editable="false"
      :icon="row.library ? 'mdi-clock-outline' : 'mdi-lock-open-outline'"
      :to="row.media_item_guid && row.title ? '/media/' + row.media_item_guid : undefined"
    >
      <template #badge>
        <q-badge
          rounded
          :label="t('access.status_' + row.status)"
          :color="row.status === 'pending' ? 'grey-8' : 'primary'"
        />
      </template>
      <template #caption>
        <q-item-label caption>{{
          [
            !personal && row.requested_by,
            description(row),
            row.minutes && remainingTime(row.minutes * 60, locale),
          ]
            .filter(Boolean)
            .join(' · ')
        }}</q-item-label>
        <q-item-label caption>{{
          row.status === 'pending'
            ? localDate(row.requested_at, locale)
            : t('access.grantValid', { time: localDate(row.expires_at, locale) })
        }}</q-item-label>
      </template>
      <div v-if="!personal && row.status !== 'starting'" class="review-actions">
        <template v-if="row.status === 'pending'">
          <q-btn
            no-caps
            dense
            flat
            :label="t('access.decline')"
            :disable="busy"
            @click="review(row, 'decline')"
          />
          <q-btn
            no-caps
            dense
            unelevated
            class="q-px-md"
            color="primary"
            icon="mdi-check"
            :label="t('access.approve')"
            :disable="busy"
            @click="review(row, 'approve')"
          />
        </template>
        <q-btn
          v-else
          no-caps
          dense
          flat
          :label="t('access.revoke')"
          :disable="busy"
          @click="review(row, 'revoke')"
        />
      </div>
    </EntryCard>
    <q-btn
      v-if="more"
      dense
      no-caps
      flat
      :label="t('access.more')"
      :loading="loading"
      @click="load(true)"
    />
    <q-dialog v-model="open" :persistent="busy">
      <q-card v-if="selected" class="dialog">
        <q-form @submit="decide">
          <q-card-section>
            <h2 class="text-h6 q-ma-none">{{ t('access.' + action) }} · {{ name(selected) }}</h2>
            <div class="q-mt-xs text-grey-5">
              {{ selected.requested_by }} · {{ description(selected) }}
            </div>
            <template v-if="action === 'approve'">
              <p class="q-my-md">{{ explanation }}</p>
              <q-input
                v-if="duration"
                v-model.number="minutes"
                outlined
                type="number"
                min="1"
                max="1440"
                :label="t('access.duration')"
                :disable="busy"
                :rules="[
                  (value) =>
                    (Number.isInteger(Number(value)) && value >= 1 && value <= 1440) ||
                    t('access.invalid'),
                ]"
                hide-bottom-space
              />
            </template>
          </q-card-section>
          <q-card-actions align="right" class="q-px-md q-pb-md">
            <q-btn no-caps flat :disable="busy" :label="t('common.cancel')" @click="open = false" />
            <q-btn
              no-caps
              unelevated
              color="primary"
              :label="t('access.' + action)"
              type="submit"
              :loading="busy"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
  </div>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import { localDate, remainingTime } from 'src/shared/utils/libraryAccess'
import { acquisitionRequest } from './useAcquisition'
const props = defineProps({ personal: Boolean })
const emit = defineEmits(['visible'])
const { t, locale } = useI18n()
const q = useQuasar()
const action = ref('approve'),
  open = ref(false),
  selected = ref(null),
  busy = ref(false),
  minutes = ref(15)
const { rows, load, error, more, loading, refresh } = usePagedRows(
  async (_, page, size, signal) => {
    const params = { offset: (page - 1) * size, mine: props.personal }
    return { items: await acquisitionRequest('access', { params, signal }) }
  },
  { pageSize: 30, interval: 10000, enabled: () => !open.value },
)
watch(
  () => rows.value.length,
  (n) => emit('visible', n > 0),
)
function name(row) {
  return row.library
    ? t(row.library === 'series' ? 'shows' : row.library)
    : row.title || t('access.oneTime')
}
const duration = computed(
  () => !!selected.value && !['MOVIES', 'EPISODES'].includes(selected.value.media_type),
)
function description(row) {
  const kind =
    row.reason === 'budget_exhausted'
      ? 'extraTime'
      : row.reason === 'outside_hours'
        ? 'clock'
        : row.reason
  return t('access.' + kind)
}
const explanation = computed(() =>
  t(
    'access.' +
      (selected.value?.library
        ? selected.value.reason === 'budget_exhausted'
          ? 'extraHint'
          : 'outsideHint'
        : duration.value
          ? 'durationHint'
          : 'finishVideo'),
  ),
)
function review(row, choice) {
  selected.value = row
  action.value = choice
  minutes.value = 15
  open.value = true
}
async function decide() {
  if (busy.value || !selected.value) return
  busy.value = true
  try {
    const data = { action: action.value }
    if (action.value === 'approve' && duration.value) data.minutes = Number(minutes.value)
    await acquisitionRequest('access/' + selected.value.guid, { method: 'post', data })
    q.notify({ type: 'positive', message: t('access.reviewSuccess') })
  } catch {
    q.notify({ type: 'warning', message: t('common.actionFailed') })
  } finally {
    busy.value = false
    open.value = false
    await refresh()
  }
}
</script>
<style scoped>
.reviews {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
}
.review-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 12px;
  padding: 0 12px 12px;
}
.dialog {
  width: min(420px, 94vw);
  overflow-wrap: anywhere;
  border-radius: 16px;
}
</style>
