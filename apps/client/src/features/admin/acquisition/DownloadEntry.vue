<template>
  <EntryCard
    :label="row.label"
    :to="row.media_item_guid ? '/media/' + row.media_item_guid : undefined"
  >
    <template #avatar>
      <q-icon
        class="admin-glyph"
        role="img"
        :aria-label="statusLabel"
        :name="downloadStatusIcon(row.phase || row.status)"
        :color="color"
        size="21px"
      />
    </template>
    <template #caption>
      <q-item-label caption class="meta">
        {{ [state, row.downloader_name, row.started_by_name, age].filter(Boolean).join(' · ') }}
      </q-item-label>
    </template>
    <template #actions>
      <q-item-section side>
        <div class="row no-wrap">
          <q-btn
            v-if="row.can_retry_submission || (isTransfer && !row.paused_by_queue)"
            round
            flat
            :icon="row.can_retry_submission ? 'mdi-refresh' : paused ? 'mdi-play' : 'mdi-pause'"
            :aria-label="toggleLabel + ' · ' + row.label"
            :disable="!!busy"
            :loading="busy === row.guid"
            @click="$emit('toggle')"
          >
            <q-tooltip>{{ toggleLabel }}</q-tooltip>
          </q-btn>
          <q-btn
            v-if="failed"
            round
            flat
            icon="mdi-information-outline"
            :aria-label="t('adminDownloads.failureDetails') + ' · ' + row.label"
            @click="showFailure"
          >
            <q-tooltip>{{ t('adminDownloads.failureDetails') }}</q-tooltip>
          </q-btn>
          <q-btn
            round
            flat
            icon="mdi-trash-can-outline"
            :disable="!!busy"
            :aria-label="t('common.delete') + ' · ' + row.label"
            @click="$emit('remove')"
          >
            <q-tooltip>{{ t('common.delete') }}</q-tooltip>
          </q-btn>
        </div>
      </q-item-section>
    </template>
    <div v-if="showProgress || detail" class="details">
      <template v-if="showProgress">
        <q-linear-progress
          rounded
          size="5px"
          :value="(row.progress ?? 0) / 100"
          :indeterminate="row.progress == null"
          :aria-label="row.phase ? statusLabel : t('adminDownloads.columns.progress')"
          :color="row.phase ? color : paused ? 'warning' : 'primary'"
          track-color="grey-8"
        />
        <div v-if="row.progress != null || row.speed_bps" class="progress-data">
          <strong v-if="row.progress != null">{{ Math.floor(row.progress) }} %</strong>
          <span v-if="row.total_bytes">
            <template v-if="row.downloaded_bytes < row.total_bytes"
              >{{ bytes(row.downloaded_bytes) }} /
            </template>
            {{ bytes(row.total_bytes) }}
          </span>
          <div class="live" v-if="row.speed_bps">
            <span><q-icon name="mdi-arrow-down" /> {{ formatSpeed(row.speed_bps) }}</span>
            <span v-if="row.eta_seconds != null">{{
              t('adminDownloads.remaining', { time: formatTime(row.eta_seconds) })
            }}</span>
          </div>
        </div>
      </template>
      <div
        v-if="detail"
        class="note"
        :class="{
          ellipsis: !row.can_retry_submission && !row.downloader_result,
          'text-red-4': failed,
          'text-warning': row.can_retry_submission,
        }"
        :title="detail"
      >
        {{ detail }}
      </div>
    </div>
  </EntryCard>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Dialog } from 'quasar'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import {
  formatFileSize,
  formatRelativeTime,
  formatTime,
  formatSpeed,
} from 'src/shared/composables/useMediaFormatters'
import {
  downloadDetail,
  downloadStatusColor,
  downloadStatusIcon,
} from '../dashboard/downloadStatus'

const props = defineProps({ row: { type: Object, required: true }, busy: String })
defineEmits(['toggle', 'remove'])
const { t, locale } = useI18n()
const paused = computed(() => props.row.status === 'paused')
const failed = computed(() => props.row.group === 'failed')
const isTransfer = computed(() =>
  ['paused', 'downloading', 'queued', 'in_progress'].includes(props.row.status),
)
const toggleLabel = computed(() => {
  if (props.row.can_retry_submission) return t('adminDownloads.submission.retry')
  return t(paused.value ? 'common.resume' : 'common.pause')
})
const color = computed(() => downloadStatusColor(props.row.phase || props.row.status))
const statusLabel = computed(() =>
  t('adminDownloads.statuses.' + (props.row.phase || props.row.status), props.row.status),
)
const age = computed(
  () => props.row.created_at && formatRelativeTime(props.row.created_at, locale.value, 'short'),
)
const showProgress = computed(
  () => isTransfer.value && (props.row.status !== 'queued' || props.row.progress > 0),
)
const bytes = (value) => formatFileSize(value, { maxDecimals: value >= 1024 ** 3 ? 2 : 0 })
const detail = computed(() => downloadDetail(props.row, t))
const state = computed(() => {
  const { phase, total_bytes } = props.row
  if (!phase && props.row.speed_bps > 0) return ''
  return [statusLabel.value, !showProgress.value && total_bytes && bytes(total_bytes)]
    .filter(Boolean)
    .join(' · ')
})
function showFailure() {
  const action = props.row.retry_action || 'unknown'
  Dialog.create({
    title: props.row.label,
    message: [detail.value, t('adminDownloads.retry.' + action)].filter(Boolean).join(' · '),
  })
}
</script>

<style scoped lang="scss">
.meta {
  overflow-wrap: anywhere;
  color: var(--admin-muted, #aaa) !important;
  line-height: 1.5 !important;
}
.details {
  padding: 0 var(--inset) 16px;
  color: #bdbdbd;
  font-size: 13px;
}
.progress-data,
.live {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 5px 16px;
  font-variant-numeric: tabular-nums;
}
.progress-data {
  margin-top: 9px;
  strong {
    color: white;
  }
  span {
    white-space: nowrap;
  }
  & + .note {
    margin-top: 6px;
  }
}
.live {
  margin-left: auto;
  span:first-child {
    color: white;
  }
}
@container services (max-width: 470px) {
  .live {
    margin: 0;
    width: 100%;
    justify-content: space-between;
  }
}
</style>
