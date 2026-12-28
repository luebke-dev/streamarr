<template>
  <EntryList
    class="downloaders"
    :embedded="embedded"
    :title="t('adminDownloaders.title')"
    :rows="rows"
    :loading="loading"
    :disable-add="configError || loading"
    :error="
      configError
        ? t('adminDownloaders.loadError')
        : discoveryError
          ? t('adminDownloaders.discoveryError')
          : ''
    "
    :sort-label="t('adminDownloaders.sort')"
    :sort-fields="sortFields"
    :add-label="t('adminDownloaders.addDownloader')"
    :no-results="t('adminDownloaders.noResults')"
    :empty-label="t('adminDownloaders.empty')"
    @add="editor.open()"
  >
    <template #default="{ row }">
      <EntryCard
        :label="row.label"
        :icon="iconFor(row)"
        :editable="!!row.entry"
        :embedded="embedded"
        :host="row.entry?.host"
        :info="row.entry ? connectionInfo(row.entry) : ''"
        @edit="edit(row)"
        @remove="confirmDelete(row.entry)"
      >
        <template #badge>
          <span
            v-if="row.connected"
            class="vpn-status connected"
            role="img"
            :aria-label="vpnLabel(row.monitor)"
            :title="vpnLabel(row.monitor)"
          >
            <q-icon name="mdi-shield-check" size="18px" />
          </span>
        </template>
        <template #caption>
          <q-item-label
            v-if="row.message || (row.monitor && !row.connected)"
            caption
            class="status"
          >
            <span v-if="row.message" class="service-state">
              <span
                class="status-dot"
                :class="{
                  warning: row.service && (!row.service.detected || !row.service.ready),
                }"
              />
              {{ row.message }}
            </span>
            <span
              v-if="row.monitor && !row.connected"
              class="vpn-status"
              :class="{ waiting: !row.monitor.status || row.monitor.status.enabled }"
            >
              <q-icon name="mdi-shield-outline" size="14px" />
              {{ vpnLabel(row.monitor) }}
            </span>
          </q-item-label>
          <q-item-label v-if="!row.service" caption class="endpoint" :title="row.host">{{
            row.host?.replace(/^https?:\/\//i, '')
          }}</q-item-label>
        </template>
        <template v-if="!row.entry" #actions>
          <q-item-section v-if="row.service?.detected && !configError && !discoveryError" side>
            <q-btn
              v-if="row.service.ready"
              flat
              no-caps
              class="adopt"
              :disable="loading"
              :label="t('setupGuide.adopt')"
              @click="edit(row)"
            />
            <q-btn
              v-if="row.tunnel"
              round
              flat
              icon="mdi-pencil-outline"
              :aria-label="t('common.edit') + ' ' + row.label"
              @click="edit(row)"
            />
          </q-item-section>
        </template>
        <DownloaderActivity
          v-if="row.monitor"
          :monitor="row.monitor"
          :entry="embedded ? null : row.entry"
          :torrent="row.type === 'torrent_downloader'"
        />
      </EntryCard>
    </template>
    <template #dialogs>
      <DownloaderDialog ref="editor" @saved="refreshServices" />
      <ConfirmDeleteDialog
        v-if="!embedded"
        v-model="showDeleteDialog"
        :message="t('adminDownloaders.confirmDelete')"
        :loading="deleting"
        @confirm="performDelete"
      />
    </template>
  </EntryList>
</template>
<script setup>
import { ref, computed } from 'vue'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import {
  listDownloaders,
  discoverInternalDownloaders,
  deleteDownloader,
} from 'src/features/admin/acquisition/acquisitionAdminService'
import { useDownloaderStatus } from 'src/features/admin/acquisition/downloaders/useDownloaderStatus'
import DownloaderActivity from 'src/features/admin/acquisition/downloaders/DownloaderActivity.vue'
import DownloaderDialog from 'src/features/admin/acquisition/downloaders/DownloaderDialog.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import { useListDelete } from 'src/shared/composables/useResourceList'

defineProps({ embedded: Boolean })
const { t, locale } = useI18n()
const q = useQuasar()
const editor = ref(null)
const services = ref([])
const configured = ref([])
const loading = ref(false)
const configError = ref(false)
const discoveryError = ref(false)
const sortFields = ['label', 'host', 'type', 'ssl', 'verify_ssl', 'created_at'].map((key) => ({
  key,
  label:
    'adminDownloaders.columns.' + ({ verify_ssl: 'verifySSL', created_at: 'created' }[key] || key),
}))

// Match one configured client per discovered endpoint before filtering. Another
// instance of the same type at a different address must stay editable.
function endpoint(row) {
  const host = (row.host || '').replace(/\/+$/, '')
  try {
    const url = new URL(host)
    return url.origin + url.pathname.replace(/\/+$/, '')
  } catch {
    return host
  }
}
function clientRow(service, entry) {
  const client = entry ?? service
  return {
    key: service?.type ?? entry.guid,
    label: client.label || service?.label || client.host,
    host: client.host,
    type: client.type,
    ssl: client.ssl,
    verify_ssl: client.verify_ssl,
    created_at: client.created_at || '',
    service,
    entry,
  }
}
const inventory = computed(() => {
  const rest = [...configured.value]
  const discovered = services.value.map((service) => {
    const index = rest.findIndex(
      (entry) => entry.type === service.type && endpoint(entry) === endpoint(service),
    )
    return clientRow(service, index < 0 ? null : rest.splice(index, 1)[0])
  })
  return [...discovered, ...rest.map((entry) => clientRow(null, entry))]
})
const monitors = useDownloaderStatus(inventory)
const rows = computed(() =>
  inventory.value.map((row) => {
    const monitor = monitors.value.get(row.key)
    return {
      ...row,
      searchTerms: row.service?.label,
      monitor,
      tunnel: row.service && monitor,
      connected: Boolean(monitor?.status?.enabled && monitor.status.state === 'connected'),
      message: row.service && status(row.service, row.entry),
    }
  }),
)
const { showDeleteDialog, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (entry) => deleteDownloader(entry.guid),
  errorContext: 'downloaders',
  refresh: refreshServices,
  onError: () => q.notify({ type: 'negative', message: t('adminDownloaders.deleteError') }),
})

function edit(row) {
  editor.value.open(row.entry ?? row.service, row.tunnel)
}
function iconFor(row) {
  if (row.type === 'usenet_downloader') return 'mdi-server-network'
  if (row.type === 'torrent_downloader') return 'mdi-share-variant-outline'
  if (row.type === 'ytdlp_downloader') return 'mdi-youtube'
  return 'mdi-download-network-outline'
}
function status(service, entry) {
  if (!service.detected) return t('setupGuide.serviceUnavailable')
  if (!service.ready) return t('setupGuide.providerSetup')
  if (configError.value) return t('adminDownloaders.unknown')
  return entry ? '' : t('setupGuide.detected')
}
function vpnLabel(monitor) {
  const state = monitor.status?.state || (monitor.reading ? 'checking' : 'unavailable')
  return 'VPN · ' + t('adminDownloaders.wireguard.' + state)
}
function connectionInfo(entry) {
  const type = services.value.find((row) => row.type === entry.type)?.label || entry.type
  const created = entry.created_at && new Date(entry.created_at).toLocaleDateString(locale.value)
  const ssl =
    entry.ssl || entry.host?.startsWith('https:')
      ? t(entry.verify_ssl ? 'adminDownloaders.verified' : 'adminDownloaders.unverified')
      : 'HTTP'
  return [type !== entry.label && type, ssl, created].filter(Boolean).join(' · ')
}
let generation = 0
async function refreshServices(quiet = false) {
  const request = ++generation
  if (quiet !== true) loading.value = true
  const [discovery, clients] = await Promise.allSettled([
    discoverInternalDownloaders(),
    listDownloaders(),
  ])
  if (request !== generation) return
  discoveryError.value = discovery.status === 'rejected'
  configError.value = clients.status === 'rejected'
  services.value =
    discovery.value ?? services.value.map((s) => ({ ...s, detected: false, ready: false }))
  configured.value = clients.value ?? (quiet === true ? configured.value : [])
  loading.value = false
}
usePageRefresh(() => refreshServices(inventory.value.length > 0), 30000, {
  immediate: true,
  enabled: () => !deleting.value && !loading.value && !showDeleteDialog.value,
})
</script>
<style scoped lang="scss">
.endpoint {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.status,
.endpoint {
  color: #b3b7be;
  font-size: 13px;
  margin-top: 6px;
}
.status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  .service-state {
    display: inline-flex;
    align-items: center;
    gap: 7px;
  }
  .status-dot {
    flex: none;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #89b9ff;
    &.warning {
      background: #efb35c;
    }
  }
}
@container services (max-width: 430px) {
  .status {
    flex-direction: column;
    align-items: flex-start;
  }
}
.vpn-status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 7px;
  border-radius: 6px;
  background: #ffffff0d;
  font-size: 12px;
  &.connected {
    color: #59ddb2;
    background: transparent;
    padding: 0;
    flex: none;
  }
  &.waiting {
    color: #ffcb75;
  }
}
.adopt {
  background: #68aaff1e;
  color: #a9cfff;
  padding-inline: 12px;
  min-height: 40px;
}
@container services (max-width: 360px) {
  .adopt {
    font-size: 13px;
    padding-inline: 7px;
  }
  .status {
    font-size: 12px;
  }
}
</style>
