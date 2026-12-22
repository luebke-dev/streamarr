<template>
  <q-btn
    flat
    dense
    round
    icon="mdi-remote"
    :class="{ 'text-light-blue-3': selectedRemoteDevice }"
    :aria-label="$t('remoteControl.title')"
  >
    <q-menu @before-show="loadDevices">
      <q-list dark style="width: 340px; max-width: 94vw">
        <q-item-label header>{{ $t('remoteControl.title') }}</q-item-label>

        <q-item clickable v-close-popup @click="remoteControlStore.clearTargetDevice()">
          <q-item-section avatar><q-icon name="mdi-play-circle-outline" /></q-item-section>
          <q-item-section>{{ $t('remoteControl.localPlayback') }}</q-item-section>
          <q-item-section v-if="!selectedRemoteDevice" side
            ><q-icon name="mdi-check" color="primary"
          /></q-item-section>
        </q-item>
        <q-separator />
        <q-item v-if="failed && !devicesLoading">
          <q-item-section class="text-negative">{{ $t('remoteControl.loadError') }}</q-item-section>
          <q-item-section side
            ><q-btn
              round
              dense
              flat
              icon="mdi-refresh"
              :aria-label="$t('common.refresh')"
              @click="loadDevices"
          /></q-item-section>
        </q-item>
        <!-- Loading State -->
        <q-item v-if="devicesLoading">
          <q-item-section avatar>
            <q-spinner color="primary" size="sm" />
          </q-item-section>
          <q-item-section>
            <q-item-label>{{ $t('remoteControl.loading') }}</q-item-label>
          </q-item-section>
        </q-item>

        <!-- No Devices -->
        <q-item v-else-if="!failed && remoteTargets.length === 0">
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
import { getDeviceIcon, otherOnlineDevices, targetKey } from 'src/utils/onlineDevices'
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'stores/auth'
import { useRemoteControlStore } from 'stores/remoteControl'
import { getMyDevices, discoverCastTargets } from 'src/services/mediaComponentsService'
import { logger } from 'src/utils/logger'
const { t } = useI18n()
const authStore = useAuthStore()
const remoteControlStore = useRemoteControlStore()

const devicesLoading = ref(false)
const userDevices = ref([])
const castTargets = ref([])
const selectedRemoteDevice = computed(() => remoteControlStore.targetDevice)
const failed = ref(false)
const remoteTargets = computed(() => [
  ...otherOnlineDevices(userDevices.value, authStore.deviceId),
  ...castTargets.value,
])

async function loadDevices() {
  if (devicesLoading.value) return
  devicesLoading.value = true
  failed.value = false
  userDevices.value = []
  castTargets.value = []
  const owner = authStore.user?.guid
  try {
    const [devicesResult, castResult] = await Promise.allSettled([
      getMyDevices({ page_size: 50 }),
      discoverCastTargets({ native: true }),
    ])
    if (owner !== authStore.user?.guid) return
    failed.value = devicesResult.status === 'rejected' && castResult.status === 'rejected'
    if (devicesResult.status === 'fulfilled') {
      userDevices.value = devicesResult.value.items || []
    } else {
      logger.error('Failed to load devices:', devicesResult.reason)
    }
    if (castResult.status === 'fulfilled') {
      castTargets.value = (castResult.value.items || [])
        .filter((target) => target.enabled && target.protocol !== 'streamarr')
        .map((target) => ({
          ...target,
          is_cast_target: true,
          guid: target.id,
        }))
    } else {
      logger.error('Failed to load cast targets:', castResult.reason)
    }
  } finally {
    devicesLoading.value = false
  }
}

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
