<template>
  <q-dialog v-model="showSessionDialog">
    <q-card dark style="width: 660px; max-width: 94vw">
      <q-card-section class="row items-center q-gutter-sm">
        <q-icon name="mdi-card-account-details-outline" color="secondary" size="sm" />
        <div class="text-h6">{{ $t('adminDevices.sessionTitle') }}</div>
        <q-space />
      </q-card-section>

      <q-separator />

      <q-card-section v-if="sessionLoading" class="text-center q-pa-lg">
        <q-spinner color="primary" size="32px" />
      </q-card-section>

      <q-card-section v-else-if="!selectedSession" class="text-grey">
        {{ $t('adminDevices.sessionUnavailable') }}
      </q-card-section>

      <q-card-section v-else class="q-gutter-md">
        <q-list dense bordered separator>
          <q-item>
            <q-item-section>
              <q-item-label caption>{{ $t('adminDevices.fieldDeviceId') }}</q-item-label>
              <q-item-label class="text-mono">{{ sessionDevice.device_id }}</q-item-label>
            </q-item-section>
            <q-item-section side>
              <q-badge
                :color="sessionDevice.is_ws_connected ? 'positive' : 'grey'"
                :label="
                  sessionDevice.is_ws_connected
                    ? $t('adminDevices.onlineShort')
                    : $t('adminDevices.offlineShort')
                "
              />
            </q-item-section>
          </q-item>

          <q-item>
            <q-item-section>
              <q-item-label caption>{{ $t('adminDevices.sessionConnection') }}</q-item-label>
              <q-item-label>{{ sessionConnectionSummary }}</q-item-label>
            </q-item-section>
          </q-item>

          <q-item v-if="sessionNowPlaying">
            <q-item-section>
              <q-item-label caption>{{ $t('adminDevices.nowPlaying') }}</q-item-label>
              <q-item-label>{{
                sessionNowPlaying.media_title || $t('common.unknown')
              }}</q-item-label>
              <q-item-label caption>
                {{ formatMediaType(sessionNowPlaying.media_type) }} ·
                {{ formatPlaybackTime(sessionNowPlaying.position_seconds) }} /
                {{ formatPlaybackTime(sessionNowPlaying.duration_seconds) }}
              </q-item-label>
              <q-linear-progress
                :value="(sessionNowPlaying.progress_percentage || 0) / 100"
                color="primary"
                size="5px"
                class="q-mt-xs"
              />
            </q-item-section>
            <q-item-section side>
              <q-badge
                :color="sessionNowPlaying.is_playing ? 'positive' : 'warning'"
                :label="
                  sessionNowPlaying.is_playing
                    ? $t('adminDevices.playing')
                    : $t('adminDevices.paused')
                "
              />
            </q-item-section>
          </q-item>

          <q-item>
            <q-item-section>
              <q-item-label caption>{{ $t('adminDevices.capabilities') }}</q-item-label>
              <q-item-label>{{ sessionCapabilitySummary }}</q-item-label>
              <div class="q-mt-xs q-gutter-xs">
                <q-chip
                  v-for="command in visibleSessionCommands"
                  :key="command"
                  dense
                  square
                  color="grey-8"
                  text-color="white"
                >
                  {{ command }}
                </q-chip>
              </div>
            </q-item-section>
          </q-item>

          <q-item>
            <q-item-section>
              <q-item-label caption>{{ $t('adminDevices.queueState') }}</q-item-label>
              <q-item-label>{{ sessionQueueSummary }}</q-item-label>
            </q-item-section>
          </q-item>
        </q-list>

        <div v-if="sessionRecentCommands.length > 0">
          <div class="text-subtitle2 q-mb-sm">{{ $t('adminDevices.recentCommands') }}</div>
          <q-list dense bordered separator>
            <q-item v-for="command in sessionRecentCommands" :key="command.guid">
              <q-item-section>
                <q-item-label>{{ command.message }}</q-item-label>
                <q-item-label caption>{{ formatDate(command.created_at) }}</q-item-label>
              </q-item-section>
            </q-item>
          </q-list>
        </div>
      </q-card-section>

      <q-card-actions align="right">
        <q-btn flat :label="$t('common.close')" v-close-popup />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { getDeviceSession } from 'src/features/admin/access/accessAdminService'
import { useDeviceFormatters } from 'src/shared/devices/useDeviceFormatters'
import { logger } from 'src/shared/utils/logger'

const { t } = useI18n()
const { formatDate, formatRelativeTime, formatPlaybackTime, formatMediaType } =
  useDeviceFormatters()
const showSessionDialog = ref(false)
const sessionLoading = ref(false)
const selectedSessionDevice = ref(null)
const selectedSession = ref(null)
const sessionDevice = computed(
  () => selectedSession.value?.device || selectedSessionDevice.value || {},
)
const sessionNowPlaying = computed(() => selectedSession.value?.now_playing || null)
const sessionCapabilities = computed(() => selectedSession.value?.capabilities || {})
const sessionQueueState = computed(() => selectedSession.value?.queue_state || {})
const sessionRecentCommands = computed(() => selectedSession.value?.recent_commands || [])
const visibleSessionCommands = computed(() =>
  (sessionCapabilities.value.supported_commands || []).slice(0, 8),
)
const sessionConnectionSummary = computed(() => {
  const active = selectedSession.value?.active_session
  if (!active) return t('adminDevices.noActiveSession')
  return t('adminDevices.activeSessionSummary', {
    connections: active.connection_count,
    subscriptions: active.subscription_count,
    lastSeen: formatRelativeTime(active.last_seen_at),
  })
})
const sessionCapabilitySummary = computed(() => {
  const profile = sessionCapabilities.value.profile_id || t('common.unknown')
  const codecs = [
    ...(sessionCapabilities.value.supported_video_codecs || []),
    ...(sessionCapabilities.value.supported_audio_codecs || []),
  ].slice(0, 5)
  return codecs.length
    ? `${profile} · ${codecs.join(', ')}`
    : t('adminDevices.profileOnly', { profile })
})
const sessionQueueSummary = computed(() => {
  const items = sessionQueueState.value.items || []
  if (!items.length) return t('adminDevices.queueEmpty')
  const current =
    items[sessionQueueState.value.current_index ?? sessionQueueState.value.start_index ?? 0]
  return t('adminDevices.queueSummary', {
    count: items.length,
    current: current?.media_title || current?.title || t('common.unknown'),
  })
})

function viewDeviceSession(device) {
  selectedSessionDevice.value = device
  selectedSession.value = null
  showSessionDialog.value = true
  loadDeviceSession(device)
}

async function loadDeviceSession(device = selectedSessionDevice.value) {
  if (!device?.guid) return
  sessionLoading.value = !selectedSession.value
  try {
    const result = await getDeviceSession(device.guid)
    if (selectedSessionDevice.value?.guid === device.guid) selectedSession.value = result
  } catch (error) {
    if (selectedSessionDevice.value?.guid !== device.guid) return
    selectedSession.value = null
    logger.error('Error loading device session:', error)
  } finally {
    if (selectedSessionDevice.value?.guid === device.guid) sessionLoading.value = false
  }
}

defineExpose({ open: viewDeviceSession })
usePageRefresh(loadDeviceSession, 5000, {
  enabled: () => showSessionDialog.value && !sessionLoading.value,
})
</script>
<style scoped>
.text-mono {
  font-family: monospace;
  overflow-wrap: anywhere;
}
</style>
