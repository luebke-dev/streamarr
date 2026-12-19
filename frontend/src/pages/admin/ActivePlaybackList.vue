<template>
  <div class="playbacks">
    <router-link
      v-if="resources && (resources.tx_bps != null || resources.gpus?.length)"
      to="/admin/monitor"
      class="row items-center q-gutter-x-md q-px-md q-pb-sm text-caption text-grey-4"
      style="text-decoration: none"
    >
      <span v-if="resources.tx_bps != null">
        <q-icon name="mdi-upload-network-outline" />
        {{ t('adminDashboard.hostUpload') }} {{ ((resources.tx_bps * 8) / 1e6).toFixed(1) }} Mbit/s
      </span>
      <span v-for="(gpu, i) in resources.gpus" :key="i">
        <q-icon name="mdi-expansion-card" /> {{ gpu.name }} · {{ gpu.busy }} %
      </span>
    </router-link>
    <div v-if="unavailable.length" role="alert" class="text-warning q-pa-md">
      {{ t('adminDashboard.stale') }}
      {{ unavailable.map((key) => t('sessionsPage.' + key)).join(', ') }}
    </div>
    <div v-for="item in paused" :key="item.player_id" class="row items-center q-px-md q-py-sm">
      <span class="col ellipsis">{{ item.user_name }} · {{ title(item) }}</span>
      <q-btn
        flat
        dense
        no-caps
        icon="mdi-play"
        color="teal-4"
        :label="t('sessionsPage.resumePlayer')"
        @click="control(item, 'resume')"
      />
      <q-btn
        flat
        dense
        round
        icon="mdi-close"
        :aria-label="t('sessionsPage.cancel')"
        @click="forget(item)"
      />
    </div>
    <template v-for="row in visible" :key="row.kind + ':' + row.session_id">
      <GameSessionRow v-if="row.kind === 'game'" :game="row">
        <q-btn
          flat
          dense
          no-caps
          color="negative"
          icon="mdi-stop"
          :label="t('sessionsPage.terminateSession')"
          @click="confirm([row])"
        />
        <q-btn
          flat
          dense
          no-caps
          icon="mdi-message-outline"
          :label="t('sessionsPage.messagePlayer')"
          @click="write(row)"
        />
      </GameSessionRow>
      <q-expansion-item v-else dense-toggle class="media-row">
        <template #header>
          <q-item-section avatar>
            <PlaybackPreview :row="row" :icon="playbackIcon(row)" />
          </q-item-section>
          <q-item-section>
            <q-item-label class="ellipsis">{{ title(row) }}</q-item-label>
            <q-item-label caption class="text-grey-5">
              {{ row.user_name || t('sessionsPage.anonymous') }} · {{ mode(row) }}
            </q-item-label>
            <q-item-label
              v-if="row.video_codec || row.audio_codec || row.source_codec || row.source_resolution"
              caption
              class="text-grey-4"
            >
              {{
                [
                  row.resolution || row.source_resolution,
                  row.video_codec || row.source_codec,
                  row.audio_codec,
                  row.video_bitrate || (row.source_bitrate ? row.source_bitrate + ' kbit/s' : null),
                ]
                  .filter(Boolean)
                  .join(' · ')
              }}
            </q-item-label>
            <q-linear-progress
              v-if="row.duration > 0"
              class="q-mt-xs"
              rounded
              :value="Math.min(1, (row.position || 0) / row.duration)"
            />
          </q-item-section>
          <q-item-section side class="text-grey-4">
            <template v-if="row.position != null"
              >{{ formatTime(row.position)
              }}<template v-if="row.duration"> / {{ formatTime(row.duration) }}</template></template
            >
            <template v-else>{{ formatTime(row.duration_seconds) }}</template>
          </q-item-section>
        </template>
        <div class="details q-px-md q-pb-md">
          <span v-for="[key, value] in details(row)" :key="key"
            >{{ t('sessionsPage.' + key) }} · {{ value }}</span
          >
          <template v-if="row.player_id">
            <q-btn
              flat
              dense
              no-caps
              icon="mdi-pause"
              :label="t('sessionsPage.pausePlayer')"
              @click="control(row, 'pause')"
            />
            <q-btn
              flat
              dense
              no-caps
              icon="mdi-message-outline"
              :label="t('sessionsPage.messagePlayer')"
              @click="write(row)"
            />
          </template>
          <q-btn
            flat
            dense
            no-caps
            color="negative"
            icon="mdi-stop"
            :label="t('sessionsPage.terminateSession')"
            :disable="row.can_stop === false"
            @click="confirm([row])"
          />
        </div>
      </q-expansion-item>
    </template>
    <div v-if="!rows.length && !unavailable.length" class="q-pa-lg text-center text-grey-5">
      {{ t('sessionsPage.noActiveSessionsHint') }}
    </div>
    <q-dialog v-model="dialog" persistent>
      <q-card>
        <q-card-section>{{ message }}</q-card-section>
        <q-card-actions align="right">
          <q-btn flat no-caps :disable="stopping" :label="t('sessionsPage.cancel')" v-close-popup />
          <q-btn
            flat
            no-caps
            color="negative"
            :label="t('sessionsPage.terminate')"
            :loading="stopping"
            @click="stop"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </div>
</template>

<script setup>
import PlaybackPreview from './PlaybackPreview.vue'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Notify, Dialog } from 'quasar'
import { formatTime } from 'src/composables/useMediaFormatters'
import { stopActivePlayback, controlPlayer, messageGame } from 'src/services/systemAdminService'
import GameSessionRow from './GameSessionRow.vue'

const props = defineProps({
  rows: { type: Array, required: true },
  unavailable: { type: Array, default: () => [] },
  resources: Object,
  limit: Number,
})
const emit = defineEmits(['refresh'])
const { t } = useI18n()
const visible = computed(() => (props.limit ? props.rows.slice(0, props.limit) : props.rows))
const title = (row) => row.content_title || row.content_id || t('sessionsPage.unknown')
function playbackIcon(row) {
  if (row.kind === 'pip') return 'mdi-picture-in-picture-bottom-right'
  return row.kind === 'direct' ? 'mdi-play-circle-outline' : 'mdi-movie-cog-outline'
}
function mode(row) {
  if (row.kind === 'pip') return ['PiP', row.game_title].filter(Boolean).join(' · ')
  return row.kind === 'direct' || row.is_transcoding === false
    ? t('sessionsPage.direct')
    : t('sessionsPage.colTranscoding')
}
function details(row) {
  return [
    [
      'original',
      [
        row.source_resolution,
        row.source_codec,
        row.source_bitrate && row.source_bitrate + ' kbit/s',
      ]
        .filter(Boolean)
        .join(' · '),
    ],
    ['fieldContentType', row.content_type],
    ['fieldSessionId', row.session_id],
    ['fieldContainerId', row.container_id || row.job_name],
    ['fieldStartedAt', row.started_at && new Date(row.started_at).toLocaleString()],
    ['fieldLastAccessed', row.last_accessed_at && new Date(row.last_accessed_at).toLocaleString()],
    ['fieldStartPosition', row.start_position != null ? formatTime(row.start_position) : null],
    ['fieldDuration', row.duration_seconds != null ? formatTime(row.duration_seconds) : null],
    ['fieldAudioBitrate', row.audio_bitrate],
    [
      'colProgress',
      row.transcode_progress != null ? Math.round(row.transcode_progress * 100) + ' %' : null,
    ],
  ].filter(([, value]) => value != null && value !== '')
}
const paused = ref([])
const forget = (row) => {
  paused.value = paused.value.filter((item) => item.player_id !== row.player_id)
}
watch(
  () => props.rows,
  (rows) => {
    paused.value = paused.value.filter((item) => !rows.some((r) => r.player_id === item.player_id))
  },
)
async function control(row, command, text) {
  try {
    if (row.kind === 'game') await messageGame(row.session_id, text)
    else await controlPlayer(row.player_id, command, text)
    if (command === 'pause' && !paused.value.some((item) => item.player_id === row.player_id))
      paused.value.push(row)
    if (command === 'resume') forget(row)
  } catch (error) {
    if (command === 'resume' && error.response?.status === 409) forget(row)
    Notify.create({ type: 'negative', message: t('sessionsPage.controlFailed') })
  }
}
function write(row) {
  Dialog.create({
    title: t('sessionsPage.messagePlayer'),
    message: row.user_name + ' · ' + title(row),
    html: false,
    prompt: {
      model: '',
      type: 'textarea',
      maxlength: 500,
      isValid: (value) => !!value.trim() && value.length <= 500,
    },
    cancel: true,
  }).onOk((text) => control(row, 'message', text.trim()))
}
const dialog = ref(false)
const stopping = ref(false)
const message = ref('')
let targets = []
function confirm(rows) {
  if (!rows.length) return
  targets = rows
  const row = rows[0]
  message.value =
    rows.length > 1
      ? t('sessionsPage.confirmTerminateAll', { count: rows.length })
      : t(
          row.kind === 'game' ? 'sessionsPage.confirmGame' : 'sessionsPage.confirmTerminateSingle',
          {
            content: title(row),
            count: row.devices,
            user: row.user_name || t('sessionsPage.anonymous'),
          },
        )
  dialog.value = true
}
defineExpose({
  confirmTranscodes: () =>
    confirm(props.rows.filter((row) => row.kind === 'transcode' && row.is_transcoding !== false)),
})
async function stop() {
  if (stopping.value) return
  stopping.value = true
  try {
    const results = await Promise.allSettled(targets.map((row) => stopActivePlayback(row)))
    if (results.some((result) => result.status === 'rejected')) {
      Notify.create({ type: 'negative', message: t('sessionsPage.terminateError') })
    }
  } finally {
    stopping.value = false
    dialog.value = false
    emit('refresh')
  }
}
</script>

<style scoped>
.media-row {
  border-top: 1px solid #ffffff14;
}
.details {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 18px;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.playbacks :deep(.q-expansion-item) {
  background: #ffffff04;
  border-radius: 10px;
  margin: 6px;
  overflow: hidden;
}
.playbacks :deep(.q-item) {
  padding: 12px;
  min-height: 72px;
}
.playbacks :deep(.q-item__section--main) {
  min-width: 0;
}
@media (max-width: 600px) {
  .playbacks :deep(.q-item) {
    padding: 8px;
    flex-wrap: wrap;
  }
  .playbacks :deep(.q-item__section--avatar) {
    padding-right: 8px;
    min-width: 0;
  }
  .playbacks :deep(.q-item__section--side:not(.q-item__section--avatar)) {
    font-size: 11px;
    padding-left: 4px;
  }
  .playbacks :deep(.q-item__section--main) {
    flex-basis: 45%;
  }
  .playbacks :deep(.q-item__label) {
    overflow-wrap: anywhere;
  }
}
</style>
