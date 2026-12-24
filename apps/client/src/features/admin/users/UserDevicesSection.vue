<template>
  <UserRecordPanel
    :title="t('adminUserPage.devices')"
    :empty="t('adminUserPage.noDevices')"
    icon="mdi-devices"
    :user-guid="userGuid"
    :read="getUserDevices"
    :columns="columns"
    paged
  >
    <template #name="props">
      <q-btn
        flat
        dense
        no-caps
        align="left"
        class="device-link"
        :aria-label="
          t('adminDevices.viewSession') +
          ' · ' +
          (props.row.name || props.row.browser || t('adminUserPage.unknownDevice'))
        "
        @click="sessionDialog.open(props.row)"
      >
        <span>{{ props.row.name || props.row.browser || $t('adminUserPage.unknownDevice') }}</span>
        <q-icon name="mdi-chevron-right" size="18px" />
      </q-btn>
      <div class="text-caption text-grey">{{ props.row.platform }}</div>
    </template>

    <template #status="{ row }">
      <span class="record-tag" :class="{ good: row.is_active }">{{
        t(row.is_active ? 'adminUserPage.active' : 'adminUserPage.inactive')
      }}</span>
      <span v-if="row.is_trusted" class="record-tag">{{ t('adminUserPage.trusted') }}</span>
      <span v-if="row.is_playing" class="record-tag">{{ t('adminUserPage.playing') }}</span>
    </template>

    <template #last_activity="props">
      {{ formatDate(props.row.last_activity) }}
    </template>

    <template #last_ip="props">
      <span class="text-mono">{{ props.row.last_ip_address || '-' }}</span>
    </template>
  </UserRecordPanel>
  <DeviceSessionDialog ref="sessionDialog" />
</template>
<script setup>
import UserRecordPanel from './UserRecordPanel.vue'
import { getUserDevices } from 'src/features/admin/access/accessAdminService'
import { computed, ref } from 'vue'
import DeviceSessionDialog from 'src/features/admin/devices/DeviceSessionDialog.vue'
import { useI18n } from 'vue-i18n'
import { formatDate as formatDateRaw } from 'src/shared/composables/useMediaFormatters'

defineProps({ userGuid: { type: String, required: true } })

const sessionDialog = ref(null)
const { t, locale } = useI18n()

const columns = computed(() => [
  { name: 'name', label: t('adminUserPage.deviceName'), field: 'name', align: 'left' },
  { name: 'status', label: t('adminUserPage.deviceStatus'), field: 'is_active', align: 'left' },
  {
    name: 'last_activity',
    label: t('adminUserPage.deviceLastActivity'),
    field: 'last_activity',
    align: 'left',
  },
  {
    name: 'last_ip',
    label: t('adminUserPage.deviceLastIp'),
    field: 'last_ip_address',
    align: 'left',
  },
])

const formatDate = (dateString) =>
  formatDateRaw(dateString, { locale: locale.value, fallback: t('adminUserPage.unknown') })
</script>

<style scoped>
.text-mono {
  font-family: 'Courier New', monospace;
  font-size: 0.9em;
}
</style>

<style scoped>
.device-link {
  max-width: 100%;
  margin-left: -4px;
  min-height: 40px;
  color: #a6ceff;
  text-align: left;
}
.device-link :deep(.q-btn__content) {
  flex-wrap: nowrap;
  gap: 4px;
}
.device-link span {
  min-width: 0;
}
</style>
