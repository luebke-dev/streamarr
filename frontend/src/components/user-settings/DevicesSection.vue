<template>
  <div class="my-devices">
    <header class="devices-heading">
      <div>
        <h2>{{ t('settings.devices') }}</h2>
        <p>{{ t('settings.devicesDescription') }}</p>
      </div>
      <ApproveDevice @approved="scheduleReload" />
    </header>
    <q-linear-progress v-if="loading" indeterminate color="primary" class="q-mt-md" />
    <q-banner v-if="failed" rounded class="bg-grey-10 q-mt-md" role="alert">
      {{ t('settings.deviceLoadError') }}
      <template #action
        ><q-btn
          flat
          no-caps
          icon="mdi-refresh"
          :label="t('settings.deviceRefresh')"
          @click="loadDevices"
      /></template>
    </q-banner>
    <div v-else-if="!loading && !devices.length" class="empty">
      <q-icon name="mdi-devices" size="38px" /> {{ t('settings.noDevices') }}
    </div>
    <section v-for="group in groups" :key="group.label">
      <div class="section-title">
        <h3>{{ t(group.label) }}</h3>
        <span v-if="!group.current" class="count">{{ group.items.length }}</span>
        <q-btn
          v-if="group === groups[0]"
          flat
          round
          size="sm"
          icon="mdi-refresh"
          :aria-label="t('settings.deviceRefresh')"
          :disable="loading"
          @click="loadDevices"
        />
      </div>
      <div class="device-list" :class="{ current: group.current }">
        <article v-for="device in group.items" :key="device.guid">
          <button
            :id="'account-device-' + device.guid"
            class="device-summary"
            type="button"
            :aria-expanded="expanded === device.guid"
            @click="toggle(device)"
          >
            <span class="device-icon"><q-icon :name="getDeviceIcon(device)" size="25px" /></span>
            <span class="device-copy">
              <strong>{{ deviceTitle(device) }}</strong>
              <span v-if="devicePlatform(device)">{{ devicePlatform(device) }}</span>
              <span v-if="device.is_ws_connected && device.current_media_title" class="playing"
                ><q-icon
                  :name="device.is_playing ? 'mdi-play-circle-outline' : 'mdi-pause-circle-outline'"
                />
                {{ device.current_media_title }}
                <template v-if="device.current_playback_duration">
                  ·
                  {{
                    Math.min(
                      100,
                      Math.round(
                        (100 * (device.current_playback_position || 0)) /
                          device.current_playback_duration,
                      ),
                    )
                  }}%</template
                ></span
              >
            </span>
            <span class="activity" :class="{ online: device.is_ws_connected }">
              <template v-if="device.is_ws_connected"
                ><i />{{ t('settings.deviceOnline') }}</template
              >
              <template v-else
                ><span>{{ t('settings.lastSeen') }}</span>
                {{ formatDeviceDate(device.last_activity) }}</template
              >
            </span>
            <q-icon
              :name="expanded === device.guid ? 'mdi-chevron-up' : 'mdi-chevron-down'"
              size="21px"
            />
          </button>
          <div v-if="expanded === device.guid" class="device-details">
            <div v-if="device.device_info?.app_version" class="ip">
              <q-icon name="mdi-information-outline" size="17px" /> Streamarr
              {{ device.device_info.app_version }}
            </div>
            <div v-if="device.last_ip_address" class="ip">
              <q-icon name="mdi-ip-network-outline" size="17px" /> {{ device.last_ip_address }}
            </div>
            <div class="actions">
              <q-btn
                flat
                no-caps
                icon="mdi-pencil-outline"
                :label="t('settings.deviceRename')"
                @click="editDevice(device)"
              />
              <q-btn
                flat
                no-caps
                icon="mdi-logout"
                class="remove"
                :label="t('settings.removeDevice')"
                @click="confirmRemoveDevice(device)"
              />
            </div>
            <div class="row items-center justify-between q-mb-xs">
              <strong>{{ t('settings.offlineManifest') }}</strong>
              <q-btn
                flat
                round
                size="sm"
                icon="mdi-refresh"
                :aria-label="t('settings.deviceRefresh')"
                :loading="offlineLoading[device.guid]"
                @click="loadOfflineState(device)"
              />
            </div>
            <q-banner
              v-if="offlineErrors[device.guid]"
              dense
              rounded
              class="bg-negative text-white q-mb-sm"
            >
              {{ offlineErrors[device.guid] }}
            </q-banner>
            <div class="row q-gutter-xs q-mb-sm">
              <q-chip
                v-for="status in offlineStatuses.filter((s) => offlineCounts(device)[s])"
                :key="status"
                dense
                size="sm"
                :color="offlineStatusColor(status)"
                text-color="white"
                :label="`${offlineStatusLabel(status)} ${offlineCounts(device)[status] || 0}`"
              />
            </div>
            <q-linear-progress
              v-if="offlineLoading[device.guid]"
              indeterminate
              color="primary"
              class="q-mt-sm"
            />
            <div
              v-else-if="!offlineErrors[device.guid] && offlineItems(device).length === 0"
              class="text-caption text-grey-6"
            >
              {{ $t('settings.noOfflineItems') }}
            </div>
            <q-list v-else dense separator>
              <q-item v-for="item in offlineItems(device)" :key="item.media_guid">
                <q-item-section>
                  <q-item-label lines="1">
                    {{ item.media_title || item.media_guid }}
                  </q-item-label>
                  <q-item-label caption>
                    {{ offlineItemSummary(device, item) }}
                  </q-item-label>
                  <q-linear-progress
                    v-if="item.status === 'downloading'"
                    :value="offlineProgress(item)"
                    color="primary"
                    class="q-mt-xs"
                  />
                </q-item-section>
                <q-item-section side>
                  <q-chip
                    dense
                    size="sm"
                    :color="offlineStatusColor(item.status)"
                    text-color="white"
                    :label="offlineStatusLabel(item.status)"
                  />
                </q-item-section>
              </q-item>
            </q-list>
          </div>
        </article>
      </div>
    </section>
    <!-- Edit Device Dialog -->
    <q-dialog v-model="showEditDeviceDialog">
      <q-card dark style="width: 400px; max-width: 95vw">
        <q-card-section>
          <div class="text-h6">{{ $t('settings.editDeviceTitle') }}</div>
        </q-card-section>

        <q-card-section>
          <q-input
            v-model="editDeviceForm.name"
            :label="$t('settings.customDeviceName')"
            :hint="$t('settings.customDeviceNameHint')"
            outlined
            autofocus
          />
        </q-card-section>

        <q-card-actions align="right">
          <q-btn v-close-popup flat :label="$t('common.cancel')" color="grey-7" />
          <q-btn
            flat
            :label="$t('common.save')"
            color="primary"
            :loading="savingDevice"
            @click="saveDeviceEdit"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </div>
</template>

<script setup>
import ApproveDevice from './ApproveDevice.vue'
import { useWebSocket } from 'src/composables/useWebSocket'
import { nextTick, computed, ref, onMounted, onBeforeUnmount, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import * as deviceService from 'src/services/deviceService'
import { logger } from 'src/utils/logger'
import { getStoredDeviceId } from 'src/utils/deviceIdentity'
import { useOfflineStore } from 'src/stores/offline'

const props = defineProps({ review: { type: String, default: '' } })
const ws = useWebSocket()
const emit = defineEmits(['current-device-removed'])

const $q = useQuasar()
const { t, locale } = useI18n({ useScope: 'global' })
const offlineStore = useOfflineStore()

const devices = ref([])
const loading = ref(false)
const failed = ref(false)
const expanded = ref(null)
let reloadTimer
function scheduleReload() {
  clearTimeout(reloadTimer)
  reloadTimer = setTimeout(loadDevices, 350)
}
function playback(data) {
  const d = devices.value.find((row) => row.device_id === data.device_id)
  if (!d) return
  Object.assign(d, {
    is_playing: data.is_playing,
    current_media_title: data.media_title,
    current_playback_position: data.position_seconds,
    current_playback_duration: data.duration_seconds,
  })
}
const events = {
  devices_changed: scheduleReload,
  device_revoked: scheduleReload,
  device_playback: playback,
}
watch(ws.isConnected, (online) => {
  if (online) scheduleReload()
})
onBeforeUnmount(() => {
  clearTimeout(reloadTimer)
  for (const [name, fn] of Object.entries(events)) ws.offGlobalEvent(name, fn)
})
function reviewDevice() {
  const d = devices.value.find((row) => row.guid === props.review)
  if (d && expanded.value !== d.guid) {
    toggle(d)
    nextTick(() =>
      document.getElementById('account-device-' + d.guid)?.scrollIntoView?.({ block: 'center' }),
    )
  }
}
watch(() => props.review, reviewDevice)
const groups = computed(() => {
  const current = devices.value.filter(isCurrentDevice)
  const rest = devices.value
    .filter((d) => !isCurrentDevice(d))
    .sort(
      (a, b) =>
        Number(b.is_ws_connected || false) - Number(a.is_ws_connected || false) ||
        (Date.parse(b.last_activity) || 0) - (Date.parse(a.last_activity) || 0),
    )
  return [
    { label: 'settings.currentDevice', current: true, items: current },
    {
      label: current.length ? 'settings.otherDevices' : 'settings.registeredDevices',
      current: false,
      items: rest,
    },
  ].filter((group) => group.items.length)
})
function deviceTitle(d) {
  return d.name || d.device_name || d.browser || d.platform || t('settings.unknown')
}
function devicePlatform(d) {
  return [...new Set([d.platform, d.browser])]
    .filter((part) => part && part !== deviceTitle(d))
    .join(' · ')
}
function toggle(device) {
  expanded.value = expanded.value === device.guid ? null : device.guid
  if (expanded.value && !offlineLoading.value[device.guid]) loadOfflineState(device)
}
const currentDeviceId = ref(null)
const showEditDeviceDialog = ref(false)
const editDeviceForm = ref({ guid: null, name: '' })
const savingDevice = ref(false)
const offlineStates = ref({})
const offlineLoading = ref({})
const offlineErrors = ref({})
const offlineStatuses = offlineStore.statusOrder

async function loadDevices() {
  if (loading.value) return scheduleReload()
  failed.value = false
  loading.value = true
  try {
    devices.value = await deviceService.getMyDevices()

    const storedDeviceId = getStoredDeviceId()
    if (storedDeviceId) {
      currentDeviceId.value = storedDeviceId
    }

    if (!devices.value.some((d) => d.guid === expanded.value)) expanded.value = null
  } catch (error) {
    failed.value = true
    logger.error('Failed to load devices:', error)
  } finally {
    loading.value = false
  }
}

function getDeviceIcon(device) {
  const platform = (device?.platform || '').toLowerCase()
  const browser = (device?.browser || '').toLowerCase()
  const userAgent = (device?.user_agent || '').toLowerCase()

  const kind = platform + ' ' + userAgent
  if (/smart.?tv|android tv|tvos|television/.test(kind) || platform.includes('tv')) {
    return 'mdi-television'
  }
  if (/ipad|tablet/.test(kind)) return 'mdi-tablet'
  if (/android|iphone|mobile/.test(kind) || platform === 'ios') return 'mdi-cellphone'
  if (platform.includes('mac') || platform.includes('darwin')) {
    return 'mdi-apple'
  }
  if (platform.includes('windows') || platform.includes('win')) {
    return 'mdi-microsoft-windows'
  }
  if (platform.includes('linux')) {
    return 'mdi-linux'
  }
  if (browser.includes('chrome')) return 'mdi-google-chrome'
  if (browser.includes('firefox')) return 'mdi-firefox'
  if (browser.includes('safari')) return 'mdi-apple-safari'
  if (browser.includes('edge')) return 'mdi-microsoft-edge'

  return 'mdi-devices'
}

function isCurrentDevice(device) {
  return (
    !!currentDeviceId.value &&
    (device.guid === currentDeviceId.value || device.device_id === currentDeviceId.value)
  )
}

function formatDeviceDate(dateString) {
  if (!dateString) return t('settings.never')
  const date = new Date(dateString)
  return date.toLocaleString(locale.value, {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}

function offlineItems(device) {
  return offlineStates.value[device.guid]?.items || []
}

function offlineManifestItems(device) {
  return offlineStates.value[device.guid]?.manifestItems || []
}

function offlineCounts(device) {
  return offlineStore.offlineStatusCounts(offlineItems(device))
}

function offlineStatusColor(status) {
  const colors = {
    queued: 'grey-7',
    downloading: 'info',
    ready: 'positive',
    failed: 'negative',
    removed: 'warning',
  }
  return colors[status] || 'grey'
}

function offlineStatusLabel(status) {
  const labels = {
    queued: t('settings.offlineQueued'),
    downloading: t('settings.offlineDownloading'),
    ready: t('settings.offlineReady'),
    failed: t('settings.offlineFailed'),
    removed: t('settings.offlineRemoved'),
  }
  return labels[status] || status
}

function offlineProgress(item) {
  return Math.max(0, Math.min(100, Number(item.progress) || 0)) / 100
}

function manifestEntry(device, item) {
  return offlineManifestItems(device).find(
    (manifestItem) => manifestItem.media_guid === item.media_guid,
  )
}

function offlineItemSummary(device, item) {
  if (item.error_message) return item.error_message
  const parts = []
  if (item.progress != null && item.status === 'downloading') {
    parts.push(t('settings.offlineProgress', { progress: Math.round(item.progress) }))
  }
  if (item.expires_at) {
    parts.push(t('settings.offlineExpires', { date: formatDeviceDate(item.expires_at) }))
  }
  const manifestItem = manifestEntry(device, item)
  if (manifestItem?.subtitles?.length) {
    parts.push(t('settings.offlineSubtitles', { count: manifestItem.subtitles.length }))
  }
  return parts.join(' · ') || item.media_type || t('settings.unknown')
}

function offlineErrorMessage(error) {
  const detail = error?.response?.data?.detail
  return typeof detail === 'string' ? detail : error.message || t('settings.offlineLoadError')
}

async function loadOfflineState(device) {
  if (!device?.guid) return
  offlineLoading.value = { ...offlineLoading.value, [device.guid]: true }
  offlineErrors.value = { ...offlineErrors.value, [device.guid]: '' }
  try {
    const [itemsResponse, manifestResponse] = await Promise.all([
      offlineStore.fetchDeviceOfflineItems(device.guid, { force: true }),
      offlineStore.fetchManifest({ deviceGuid: device.guid, force: true }),
    ])
    offlineStates.value = {
      ...offlineStates.value,
      [device.guid]: {
        items: itemsResponse.items || [],
        manifestItems: manifestResponse.items || [],
      },
    }
  } catch (error) {
    logger.error('Failed to load offline state:', error)
    offlineErrors.value = { ...offlineErrors.value, [device.guid]: offlineErrorMessage(error) }
  } finally {
    offlineLoading.value = { ...offlineLoading.value, [device.guid]: false }
  }
}

function editDevice(device) {
  editDeviceForm.value = {
    guid: device.guid,
    name: device.name || device.device_name || '',
  }
  showEditDeviceDialog.value = true
}

async function saveDeviceEdit() {
  savingDevice.value = true
  try {
    await deviceService.updateMyDevice(editDeviceForm.value.guid, {
      name: editDeviceForm.value.name,
    })
    showEditDeviceDialog.value = false
    await loadDevices()
  } catch (error) {
    $q.notify({ type: 'negative', message: t('settings.deviceUpdateError') })
    logger.error('Failed to update device:', error)
  } finally {
    savingDevice.value = false
  }
}

function confirmRemoveDevice(device) {
  $q.dialog({
    title: deviceTitle(device),
    message: t('settings.removeDeviceMessage'),
    cancel: { flat: true, label: t('common.cancel') },
    ok: { flat: true, label: t('settings.removeDevice'), color: 'negative' },
    persistent: true,
  }).onOk(async () => {
    await removeDevice(device)
  })
}

async function removeDevice(device) {
  try {
    await deviceService.removeMyDevice(device.guid)
    if (isCurrentDevice(device)) return emit('current-device-removed')
    await loadDevices()
  } catch (error) {
    $q.notify({ type: 'negative', message: t('settings.deviceRemoveError') })
    logger.error('Failed to remove device:', error)
  }
}

onMounted(() => {
  for (const [name, fn] of Object.entries(events)) ws.onGlobalEvent(name, fn)
  loadDevices().then(reviewDevice)
})
</script>

<style scoped lang="scss">
.devices-heading,
.section-title,
.actions,
.ip {
  display: flex;
  align-items: center;
  gap: 12px;
}
.devices-heading {
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 18px;
}
h2,
h3,
p {
  margin: 0;
  line-height: 1.35;
}
h2 {
  font-size: 24px;
  letter-spacing: -0.4px;
  font-weight: 650;
}
p {
  margin-top: 5px;
  color: var(--muted);
}
.section-title {
  margin: 24px 0 10px;
  min-height: 32px;
  gap: 9px;
}
h3 {
  font-size: 15px;
  letter-spacing: 0;
  font-weight: 600;
}
.section-title .q-btn {
  margin-left: auto;
  color: var(--muted);
}
.count {
  font-size: 12px;
  color: #cbd2de;
  background: #ffffff13;
  min-width: 22px;
  text-align: center;
  padding: 1px 6px;
  border-radius: 20px;
}
.device-list {
  border: 1px solid var(--line);
  border-radius: 16px;
  overflow: hidden;
  background: #101113;
}
.current {
  background: linear-gradient(115deg, #112339, #10161f 85%);
  border-color: #82bcff40;
}
article + article {
  border-top: 1px solid var(--line);
}
.device-summary {
  display: grid;
  grid-template-columns: 46px minmax(0, 1fr) auto 22px;
  gap: 14px;
  align-items: center;
  width: 100%;
  padding: 18px 20px;
  cursor: pointer;
  background: transparent;
  color: inherit;
  text-align: left;
  border: 0;
  font: inherit;
}
.device-summary:hover,
.device-summary[aria-expanded='true'] {
  background: #ffffff05;
}
.device-summary:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: -3px;
}
.device-summary > .q-icon {
  color: var(--muted);
}
.device-icon {
  display: grid;
  place-items: center;
  background: #ffffff0b;
  border-radius: 13px;
  width: 46px;
  height: 46px;
  color: #d0d5df;
}
.current .device-icon {
  color: var(--accent);
  background: #82bcff1c;
}
.device-copy,
.activity {
  font-size: 13px;
  color: var(--muted);
  line-height: 1.5;
}
.device-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}
.device-copy > * {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.device-copy strong {
  font-size: 16px;
  color: #f5f6f8;
  font-weight: 600;
}
.playing {
  color: var(--accent);
}
.activity {
  text-align: right;
  font-size: 12px;
}
.activity span {
  display: block;
}
.online {
  display: flex;
  align-items: center;
  gap: 7px;
  color: #72deb1;
  font-weight: 500;
}
.online i {
  width: 7px;
  height: 7px;
  background: currentColor;
  border-radius: 50%;
}
.device-details {
  border-top: 1px solid var(--line);
  padding: 16px 20px;
  overflow-wrap: anywhere;
}
.ip {
  font-size: 13px;
  gap: 6px;
  color: var(--muted);
}
.actions {
  flex-wrap: wrap;
  gap: 4px;
  padding: 8px 0 14px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 12px;
}
.actions .q-btn {
  color: var(--accent);
  padding: 8px 10px;
  font-size: 13px;
}
.actions .remove {
  color: #ff979d;
}
.empty {
  display: grid;
  justify-items: center;
  gap: 12px;
  color: var(--muted);
  padding: 36px 0;
}
@media (max-width: 600px) {
  .device-summary {
    grid-template-columns: 40px minmax(0, 1fr) 20px;
    gap: 3px 12px;
    padding: 15px 13px;
  }
  .device-icon {
    grid-row: 1/3;
    width: 40px;
    height: 40px;
    border-radius: 12px;
  }
  .device-copy {
    grid-column: 2;
  }
  .device-copy strong {
    font-size: 15px;
  }
  .device-summary > .q-icon {
    grid-area: 1/3/3/4;
  }
  .activity {
    grid-area: 2/2;
    text-align: left;
  }
  .activity span {
    display: inline;
  }
  .device-details {
    padding: 12px;
  }
  .actions .q-btn {
    font-size: 12px;
    padding: 8px 6px;
  }
}
</style>
