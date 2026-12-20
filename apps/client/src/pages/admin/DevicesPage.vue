<template>
  <q-page class="q-pa-md">
    <div class="text-h4 q-mb-md">{{ $t('adminDevices.title') }}</div>

    <q-card flat bordered>
      <q-card-section>
        <div class="row q-col-gutter-md q-mb-md items-center">
          <div class="col-12 col-md-6">
            <q-input
              v-model="filter"
              :label="$t('common.search')"
              outlined
              dark
              dense
              clearable
              debounce="300"
            >
              <template v-slot:prepend><q-icon name="mdi-magnify" /></template>
            </q-input>
          </div>
          <div class="col-12 col-md-6 row justify-end items-center">
            <q-toggle v-model="showInactive" :label="$t('adminDevices.showInactive')" />
          </div>
        </div>

        <q-table
          flat
          bordered
          dark
          ref="tableRef"
          :rows="rows"
          :columns="columns"
          row-key="guid"
          v-model:pagination="pagination"
          :loading="loading"
          :filter="filter"
          binary-state-sort
          @request="onRequest"
        >
          <template v-slot:body-cell-device_info="props">
            <q-td :props="props">
              <div class="row items-center">
                <q-icon :name="getBrowserIcon(props.row.browser)" size="sm" class="q-mr-sm" />
                <div>
                  <div>{{ props.row.browser || $t('common.unknown') }}</div>
                  <div class="text-caption text-grey">
                    {{ props.row.platform || $t('common.unknown') }}
                  </div>
                </div>
              </div>
            </q-td>
          </template>

          <template v-slot:body-cell-user="props">
            <q-td :props="props">
              <div>{{ props.row.user_name || $t('common.unknown') }}</div>
              <div class="text-caption text-grey">{{ props.row.user_email }}</div>
            </q-td>
          </template>

          <template v-slot:body-cell-playback_status="props">
            <q-td :props="props">
              <div v-if="props.row.is_playing" class="playback-status playing">
                <q-icon name="mdi-play-circle" color="positive" size="sm" class="q-mr-xs" />
                <div class="playback-info">
                  <div class="playback-title">
                    {{ props.row.current_media_title || $t('common.unknown') }}
                  </div>
                  <div class="text-caption text-grey">
                    {{ formatMediaType(props.row.current_media_type) }} ·
                    {{ formatPlaybackTime(props.row.current_playback_position) }} /
                    {{ formatPlaybackTime(props.row.current_playback_duration) }}
                  </div>
                  <q-linear-progress
                    :value="getPlaybackProgress(props.row)"
                    color="primary"
                    size="4px"
                    class="q-mt-xs"
                  />
                </div>
                <q-tooltip>
                  {{
                    $t('adminDevices.lastUpdatedAt', {
                      time: formatRelativeTime(props.row.playback_updated_at),
                    })
                  }}
                </q-tooltip>
              </div>
              <div v-else class="text-grey">
                <q-icon name="mdi-pause-circle" size="sm" class="q-mr-xs" />
                {{ $t('adminDevices.idle') }}
              </div>
            </q-td>
          </template>

          <template v-slot:body-cell-is_active="props">
            <q-td :props="props">
              <q-icon
                :name="props.value ? 'mdi-check-circle' : 'mdi-cancel'"
                :color="props.value ? 'positive' : 'negative'"
              />
            </q-td>
          </template>

          <template v-slot:body-cell-is_ws_connected="props">
            <q-td :props="props" class="text-center">
              <q-icon
                :name="props.value ? 'mdi-circle' : 'mdi-circle-outline'"
                :color="props.value ? 'positive' : 'grey-5'"
                size="sm"
              >
                <q-tooltip>{{
                  props.value ? $t('adminDevices.online') : $t('adminDevices.offline')
                }}</q-tooltip>
              </q-icon>
            </q-td>
          </template>

          <template v-slot:body-cell-last_activity="props">
            <q-td :props="props">
              <q-tooltip>{{ formatDate(props.value) }}</q-tooltip>
              {{ formatRelativeTime(props.value) }}
            </q-td>
          </template>

          <template v-slot:body-cell-actions="props">
            <q-td :props="props">
              <q-btn
                size="sm"
                color="secondary"
                round
                dense
                icon="mdi-card-account-details-outline"
                @click="sessionDialog.open(props.row)"
                class="q-mr-xs"
              >
                <q-tooltip>{{ $t('adminDevices.viewSession') }}</q-tooltip>
              </q-btn>
              <q-btn
                size="sm"
                color="primary"
                round
                dense
                icon="mdi-pencil"
                @click="editDevice(props.row)"
                class="q-mr-xs"
              />
              <q-btn
                size="sm"
                color="negative"
                round
                dense
                icon="mdi-delete"
                @click="confirmDelete(props.row)"
              />
            </q-td>
          </template>
        </q-table>
      </q-card-section>
    </q-card>

    <!-- Device Edit Dialog -->
    <q-dialog v-model="showEditDialog" persistent>
      <q-card dark style="min-width: 400px">
        <q-card-section>
          <div class="text-h6">{{ $t('adminDevices.editTitle') }}</div>
        </q-card-section>

        <q-card-section class="q-pt-none">
          <q-form @submit="saveDevice" class="q-gutter-md">
            <q-input
              outlined
              dark
              dense
              v-model="deviceForm.name"
              :label="$t('adminDevices.deviceName')"
              :hint="$t('adminDevices.deviceNameHint')"
            />

            <div class="text-caption q-mt-md">
              <div>
                <strong>{{ $t('adminDevices.fieldDeviceId') }}:</strong> {{ deviceForm.device_id }}
              </div>
              <div>
                <strong>{{ $t('adminDevices.fieldBrowser') }}:</strong>
                {{ deviceForm.browser || $t('common.unknown') }}
              </div>
              <div>
                <strong>{{ $t('adminDevices.fieldPlatform') }}:</strong>
                {{ deviceForm.platform || $t('common.unknown') }}
              </div>
              <div>
                <strong>{{ $t('adminDevices.fieldLastIp') }}:</strong>
                {{ deviceForm.last_ip_address || $t('common.unknown') }}
              </div>
              <div>
                <strong>{{ $t('adminDevices.fieldLastActivity') }}:</strong>
                {{ formatDate(deviceForm.last_activity) }}
              </div>
            </div>
          </q-form>
        </q-card-section>

        <q-card-actions align="right" class="text-primary">
          <q-btn flat :label="$t('common.cancel')" @click="cancelEdit" />
          <q-btn flat :label="$t('common.save')" @click="saveDevice" :loading="saving" />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <DeviceSessionDialog ref="sessionDialog" />
    <!-- Delete Confirmation Dialog -->
    <ConfirmDeleteDialog
      v-model="showDeleteDialog"
      :message="$t('adminDevices.deleteConfirm')"
      :loading="deleting"
      @confirm="deleteDevice"
    >
      <q-card-section>
        <q-toggle v-model="permanentDelete" :label="$t('adminDevices.permanentDelete')" />
      </q-card-section>
    </ConfirmDeleteDialog>
  </q-page>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  listDevices,
  deleteDevice as deleteDeviceRequest,
  updateDevice,
} from 'src/services/deviceService'
import { useAdminCrudList } from 'src/composables/useAdminCrudList'
import { logger } from 'src/utils/logger'
import { useDeviceFormatters } from 'src/composables/useDeviceFormatters'
import DeviceSessionDialog from 'src/components/admin/DeviceSessionDialog.vue'

import ConfirmDeleteDialog from 'src/components/ConfirmDeleteDialog.vue'

const sessionDialog = ref(null)
const { formatDate, formatRelativeTime, parseUtcDate, formatPlaybackTime, formatMediaType } =
  useDeviceFormatters()

const { t } = useI18n()
const saving = ref(false)
const showInactive = ref(false)
const showEditDialog = ref(false)
const permanentDelete = ref(false)

const {
  tableRef,
  rows,
  filter,
  loading,
  pagination,
  onRequest,
  refresh,
  showDeleteDialog,
  deleting,
  confirmDelete,
  performDelete: deleteDevice,
} = useAdminCrudList({
  fetchPage: async ({ page, rowsPerPage, filter }) => {
    const params = {
      page,
      page_size: rowsPerPage,
      include_inactive: showInactive.value,
    }
    if (filter) params.search = filter
    const data = await listDevices(params)
    return { items: data.items, total: data.total }
  },
  deleteItem: (device) => deleteDeviceRequest(device.guid, permanentDelete.value),
  initialPagination: { sortBy: 'last_activity', rowsPerPage: 20 },
  errorContext: 'devices',
})

const deviceForm = ref({
  guid: null,
  device_id: '',
  name: '',
  browser: '',
  platform: '',
  last_ip_address: '',
  last_activity: '',
})

const columns = computed(() => [
  {
    name: 'device_info',
    required: true,
    label: t('adminDevices.colDevice'),
    align: 'left',
    field: 'browser',
    sortable: true,
  },
  {
    name: 'user',
    align: 'left',
    label: t('adminDevices.colUser'),
    field: 'user_email',
    sortable: true,
  },
  {
    name: 'name',
    align: 'left',
    label: t('adminDevices.colName'),
    field: 'name',
    sortable: true,
  },
  {
    name: 'playback_status',
    align: 'left',
    label: t('adminDevices.colPlaybackStatus'),
    field: 'is_playing',
    sortable: true,
    style: 'min-width: 220px',
  },
  {
    name: 'last_activity',
    align: 'left',
    label: t('adminDevices.colLastActivity'),
    field: 'last_activity',
    sortable: true,
  },
  {
    name: 'last_ip_address',
    align: 'left',
    label: t('adminDevices.colIpAddress'),
    field: 'last_ip_address',
    sortable: false,
  },
  {
    name: 'is_active',
    align: 'center',
    label: t('adminDevices.colActive'),
    field: 'is_active',
    sortable: true,
  },
  {
    name: 'is_ws_connected',
    align: 'center',
    label: t('adminDevices.colOnline'),
    field: 'is_ws_connected',
    sortable: false,
  },
  {
    name: 'created_at',
    align: 'left',
    label: t('adminDevices.colFirstSeen'),
    field: 'created_at',
    format: (val) => (val ? parseUtcDate(val).toLocaleDateString() : '-'),
    sortable: true,
  },
  {
    name: 'actions',
    align: 'center',
    label: t('common.actions'),
    field: 'actions',
  },
])

function editDevice(device) {
  deviceForm.value = {
    guid: device.guid,
    device_id: device.device_id,
    name: device.name || '',
    browser: device.browser,
    platform: device.platform,
    last_ip_address: device.last_ip_address,
    last_activity: device.last_activity,
  }
  showEditDialog.value = true
}

function cancelEdit() {
  showEditDialog.value = false
  deviceForm.value = {
    guid: null,
    device_id: '',
    name: '',
    browser: '',
    platform: '',
    last_ip_address: '',
    last_activity: '',
  }
}

async function saveDevice() {
  saving.value = true
  try {
    await updateDevice(deviceForm.value.guid, {
      name: deviceForm.value.name || null,
    })

    refresh()
    cancelEdit()
  } catch (error) {
    logger.error('Error updating device:', error)
  } finally {
    saving.value = false
  }
}

function getBrowserIcon(browser) {
  const browserLower = (browser || '').toLowerCase()
  if (browserLower.includes('chrome')) return 'mdi-google-chrome'
  if (browserLower.includes('firefox')) return 'mdi-firefox'
  if (browserLower.includes('safari')) return 'mdi-apple-safari'
  if (browserLower.includes('edge')) return 'mdi-microsoft-edge'
  return 'mdi-web'
}

function getPlaybackProgress(device) {
  if (!device.current_playback_duration || device.current_playback_duration <= 0) return 0
  return device.current_playback_position / device.current_playback_duration
}

watch(showInactive, () => {
  refresh()
})

// Reset permanentDelete each time the dialog opens (mirrors original behavior)
watch(showDeleteDialog, (open) => {
  if (open) permanentDelete.value = false
})

onMounted(() => {
  refresh()
})
</script>

<style lang="scss" scoped>
.playback-status {
  display: flex;
  align-items: flex-start;
  gap: 4px;

  &.playing {
    .playback-info {
      flex: 1;
      min-width: 0;
    }

    .playback-title {
      font-weight: 500;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      max-width: 180px;
    }
  }
}

.text-mono {
  font-family: 'Courier New', monospace;
  font-size: 0.9em;
}
</style>
