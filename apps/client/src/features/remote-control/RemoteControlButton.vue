<template>
  <q-btn
    flat
    dense
    round
    icon="mdi-remote"
    :class="{ 'text-light-blue-3': selectedRemoteDevice }"
    :aria-label="$t('remoteControl.title')"
  >
    <q-menu v-model="open" @before-show="loadDevices">
      <q-list dark style="width: 340px; max-width: 94vw">
        <q-item-label header class="row items-center">
          {{ $t('remoteControl.title') }}
          <q-spinner
            v-if="searching"
            class="q-ml-sm"
            color="primary"
            size="16px"
            :aria-label="$t('remoteControl.loading')"
          />
        </q-item-label>

        <q-item clickable v-close-popup @click="remoteControlStore.clearTargetDevice()">
          <q-item-section avatar><q-icon name="mdi-play-circle-outline" /></q-item-section>
          <q-item-section>{{ $t('remoteControl.localPlayback') }}</q-item-section>
          <q-item-section v-if="!selectedRemoteDevice" side
            ><q-icon name="mdi-check" color="primary"
          /></q-item-section>
        </q-item>
        <q-separator />
        <q-item v-if="failed && !searching && !remoteTargets.length">
          <q-item-section class="text-negative">{{ $t('remoteControl.loadError') }}</q-item-section>
        </q-item>
        <!-- No Devices -->
        <q-item v-else-if="!searching && remoteTargets.length === 0">
          <q-item-section avatar>
            <q-icon name="mdi-devices" color="grey" />
          </q-item-section>
          <q-item-section>
            <q-item-label>{{ $t('remoteControl.noDevices') }}</q-item-label>
            <q-item-label caption>{{ $t('remoteControl.noDevicesHint') }}</q-item-label>
          </q-item-section>
        </q-item>

        <!-- Device List -->
        <template v-else>
          <q-item
            v-for="device in remoteTargets"
            :key="targetKey(device)"
            clickable
            v-close-popup
            @click="remoteControlStore.setTargetDevice(device)"
          >
            <q-item-section avatar>
              <q-icon
                :name="getDeviceIcon(device)"
                :color="device.is_playing || device.is_cast_target ? 'primary' : 'grey'"
              />
            </q-item-section>
            <q-item-section>
              <q-item-label>{{
                device.name || device.browser || $t('remoteControl.unknownDevice')
              }}</q-item-label>
              <q-item-label caption>
                <template v-if="device.is_playing && device.current_media_title">
                  <q-icon name="mdi-play" size="xs" class="q-mr-xs" />
                  {{ device.current_media_title }}
                </template>
                <template v-else-if="device.is_cast_target">
                  {{ castTargetCaption(device) }}
                </template>
                <template v-else>
                  {{ device.platform }} · {{ formatLastActivity(device.last_activity) }}
                </template>
              </q-item-label>
            </q-item-section>
            <q-item-section side v-if="targetKey(selectedRemoteDevice) === targetKey(device)">
              <q-icon name="mdi-check" color="primary" />
            </q-item-section>
          </q-item>
        </template>
      </q-list>
    </q-menu>
  </q-btn>
</template>

<script setup>
import { getDeviceIcon, targetKey } from 'src/shared/devices/onlineDevices'
import { ref, computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { discoverCastTargets } from 'src/shared/devices/deviceApi'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { useInterval } from 'src/shared/composables/useInterval'
import {
  applyPlaybackEvent,
  refreshPlaybackDevices,
  watchPlaybackDevices,
} from 'src/features/remote-control/playbackDevices'
const { t } = useI18n()
const authStore = useAuthStore()
const remoteControlStore = useRemoteControlStore()

const ws = useWebSocket()
const open = ref(false)
const userDevices = ref([])
const castTargets = ref([])
const selectedRemoteDevice = computed(() => remoteControlStore.targetDevice)
const remoteTargets = computed(() => [...userDevices.value, ...castTargets.value])
const awaitingDevices = ref(false)
const scanning = ref(false)
const deviceError = ref(false)
const castError = ref(false)
const failed = computed(() => deviceError.value && castError.value)
const searching = computed(() => scanning.value || awaitingDevices.value)
let scan
let scanAt = null

function clear() {
  scan?.abort()
  scan = null
  scanAt = null
  userDevices.value = []
  castTargets.value = []
  scanning.value = false
  awaitingDevices.value = false
  deviceError.value = false
  castError.value = false
}

watch(
  [() => authStore.user?.guid, () => authStore.deviceId],
  ([owner, local], _, cleanup) => {
    clear()
    if (!owner || !local) return
    awaitingDevices.value = true
    const stop = watchPlaybackDevices(ws, owner, local, {
      snapshot(rows) {
        userDevices.value = rows
        awaitingDevices.value = false
        deviceError.value = false
      },
      update(event, sync) {
        const device = userDevices.value.find((d) => d.device_id === event.device_id)
        if (device) applyPlaybackEvent(device, event)
        else if (open.value) void sync()
      },
      revoked: clear,
      error() {
        awaitingDevices.value = false
        deviceError.value = true
        userDevices.value = []
      },
      needsSync: () => open.value,
    })
    cleanup(() => {
      stop()
      clear()
    })
  },
  { immediate: true, flush: 'sync' },
)

// LAN discovery is opt-in on opening. It must never hold back the user's
// Streamarr devices or empty the picker while updating a recent scan.
async function loadDevices() {
  const owner = authStore.user?.guid
  if (!owner || document.hidden) return
  refreshPlaybackDevices(owner, authStore.deviceId)
  if (scan || (scanAt !== null && Date.now() - scanAt < 30000)) return
  const request = new AbortController()
  scan = request
  scanning.value = true
  try {
    const result = await discoverCastTargets({ native: true }, request.signal)
    if (request.signal.aborted) return
    castTargets.value = (result.items || [])
      .filter((target) => target.enabled && target.protocol !== 'streamarr')
      .map((target) => ({ ...target, is_cast_target: true, guid: target.id }))
    scanAt = Date.now()
    castError.value = false
  } catch {
    if (request.signal.aborted) return
    castTargets.value = []
    castError.value = true
  } finally {
    if (scan === request) {
      scan = null
      scanning.value = false
    }
  }
}

useInterval(
  () => {
    if (open.value && castError.value) void loadDevices()
  },
  10000,
  { immediate: true },
)

function castTargetCaption(device) {
  const protocol = device.protocol ? device.protocol.toUpperCase() : t('remoteControl.unknown')
  if (device.discovery_source) return `${protocol} · ${device.discovery_source}`
  return protocol
}

// Format last activity timestamp
function formatLastActivity(timestamp) {
  if (!timestamp) return t('remoteControl.unknown')
  const date = new Date(timestamp)
  const now = new Date()
  const diffMs = now - date
  const diffMins = Math.floor(diffMs / 60000)
  const diffHours = Math.floor(diffMs / 3600000)
  const diffDays = Math.floor(diffMs / 86400000)

  if (diffMins < 1) return t('remoteControl.justNow')
  if (diffMins < 60) return t('remoteControl.minutesAgo', { count: diffMins })
  if (diffHours < 24) return t('remoteControl.hoursAgo', { count: diffHours })
  return t('remoteControl.daysAgo', { count: diffDays })
}
</script>
