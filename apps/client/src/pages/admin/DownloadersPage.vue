<template>
  <component
    :is="embedded ? 'section' : QPage"
    class="downloaders"
    :class="{ 'admin-config': !embedded }"
  >
    <div v-if="embedded" class="row items-center q-mb-md q-gutter-sm">
      <h3 class="text-h6 q-my-none col">{{ t('adminDownloaders.title') }}</h3>
      <q-btn
        round
        flat
        icon="mdi-plus"
        :aria-label="t('adminDownloaders.addDownloader')"
        :disable="configError || loading"
        @click="editor.open()"
      />
    </div>
    <AdminAddButton
      v-else
      :label="t('adminDownloaders.addDownloader')"
      :disable="configError || loading"
      @click="editor.open()"
    />

    <q-banner
      v-if="configError || discoveryError"
      rounded
      role="alert"
      class="bg-grey-10 text-warning q-mb-md"
    >
      {{ t(configError ? 'adminDownloaders.loadError' : 'adminDownloaders.discoveryError') }}
    </q-banner>

    <section :aria-label="t('adminDownloaders.title')" :aria-busy="loading">
      <div v-if="inventory.length > 3 || filter" class="tools">
        <q-input v-model="filter" :label="t('common.search')" outlined dark dense clearable>
          <template #prepend><q-icon name="mdi-magnify" size="20px" /></template>
        </q-input>
        <q-btn flat round icon="mdi-sort" :aria-label="t('adminDownloaders.sort')">
          <q-menu dark auto-close>
            <q-list>
              <q-item
                v-for="field in sortFields"
                :key="field.key"
                clickable
                :active="field.key === sortBy"
                @click="sort(field.key)"
              >
                <q-item-section>{{ t('adminDownloaders.columns.' + field.label) }}</q-item-section>
                <q-item-section side v-if="field.key === sortBy">
                  <q-icon :name="descending ? 'mdi-arrow-down' : 'mdi-arrow-up'" />
                </q-item-section>
              </q-item>
            </q-list>
          </q-menu>
        </q-btn>
      </div>

      <q-skeleton v-if="loading && !inventory.length" dark height="78px" class="q-ma-md" />
      <p v-else-if="filter && !matches.size" role="status" class="text-grey-5 q-pa-md q-ma-none">
        {{ t('adminDownloaders.noResults') }}
      </p>
      <q-list dark class="clients">
        <div
          v-for="row in rows"
          :key="row.key"
          v-show="matches.has(row.key)"
          class="service-entry admin-card"
          role="listitem"
        >
          <q-item class="service" tag="div" role="group">
            <q-item-section avatar>
              <q-icon :name="iconFor(row)" size="21px" class="service-icon" />
            </q-item-section>
            <q-item-section>
              <q-item-label class="service-name">
                <span class="name" :title="row.label">{{ row.label }}</span>
                <span
                  v-if="row.connected"
                  class="vpn-status connected"
                  role="img"
                  :aria-label="vpnLabel(row.monitor)"
                  :title="vpnLabel(row.monitor)"
                >
                  <q-icon name="mdi-shield-check" size="18px" />
                </span>
              </q-item-label>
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
            </q-item-section>
            <q-item-section side v-if="row.entry">
              <q-btn
                v-if="embedded"
                round
                flat
                icon="mdi-pencil-outline"
                :aria-label="t('common.edit') + ' ' + row.entry.label"
                @click="edit(row)"
              />
              <q-btn
                v-else
                flat
                round
                icon="mdi-dots-vertical"
                :aria-label="t('common.actions') + ' ' + row.entry.label"
              >
                <q-menu dark auto-close class="downloader-menu">
                  <q-list>
                    <q-item>
                      <q-item-section>
                        <q-item-label class="name">{{ row.entry.label }}</q-item-label>
                        <q-item-label caption>{{ row.entry.host }}</q-item-label>
                        <q-item-label caption>{{ connectionInfo(row.entry) }}</q-item-label>
                      </q-item-section>
                    </q-item>
                    <q-separator dark />
                    <q-item clickable @click="edit(row)">
                      <q-item-section avatar><q-icon name="mdi-pencil-outline" /></q-item-section>
                      <q-item-section>{{ t('common.edit') }}</q-item-section>
                    </q-item>
                    <q-item clickable class="text-red-4" @click="confirmDelete(row.entry)">
                      <q-item-section avatar
                        ><q-icon name="mdi-trash-can-outline"
                      /></q-item-section>
                      <q-item-section>{{ t('common.delete') }}</q-item-section>
                    </q-item>
                  </q-list>
                </q-menu>
              </q-btn>
            </q-item-section>
            <q-item-section
              v-else-if="row.service?.detected && !configError && !discoveryError"
              side
            >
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
                v-else-if="row.tunnel"
                round
                flat
                icon="mdi-pencil-outline"
                :aria-label="t('common.edit') + ' ' + row.label"
                @click="edit(row)"
              />
            </q-item-section>
          </q-item>
          <DownloaderActivity
            v-if="row.monitor"
            :monitor="row.monitor"
            :entry="embedded ? null : row.entry"
            :torrent="row.type === 'torrent_downloader'"
          />
        </div>
      </q-list>
    </section>
    <DownloaderDialog ref="editor" @saved="refreshServices" />
    <ConfirmDeleteDialog
      v-if="!embedded"
      v-model="showDeleteDialog"
      :message="t('adminDownloaders.confirmDelete')"
      :loading="deleting"
      @confirm="performDelete"
    />
  </component>
</template>
<script setup>
import { ref, computed } from 'vue'
import { useAdminRefresh } from 'src/composables/useAdminRefresh'
import AdminAddButton from 'src/components/admin/AdminAddButton.vue'
import { QPage, useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import {
  listDownloaders,
  discoverInternalDownloaders,
  deleteDownloader,
} from 'src/services/acquisitionAdminService'
import { useDownloaderStatus } from 'src/composables/useDownloaderStatus'
import DownloaderActivity from 'src/components/admin/DownloaderActivity.vue'
import DownloaderDialog from 'src/components/admin/DownloaderDialog.vue'
import ConfirmDeleteDialog from 'src/components/ConfirmDeleteDialog.vue'
import { useAdminDelete, useAdminNameFilter } from 'src/composables/useAdminCrudList'
import { sortClientRows } from 'src/composables/useCachedClientPagination'

defineProps({ embedded: Boolean })
const { t, locale } = useI18n()
const q = useQuasar()
const editor = ref(null)
const services = ref([])
const configured = ref([])
const loading = ref(false)
const configError = ref(false)
const discoveryError = ref(false)
const sortBy = ref(null)
const descending = ref(true)
const sortFields = ['label', 'host', 'type', 'ssl', 'verify_ssl', 'created_at'].map((key) => ({
  key,
  label: { verify_ssl: 'verifySSL', created_at: 'created' }[key] || key,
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
  sortClientRows(inventory.value, sortBy.value, descending.value).map((row) => {
    const monitor = monitors.value.get(row.key)
    return {
      ...row,
      monitor,
      tunnel: row.service && monitor,
      connected: Boolean(monitor?.status?.enabled && monitor.status.state === 'connected'),
      message: row.service && status(row.service, row.entry),
    }
  }),
)
const { filter, filteredRows } = useAdminNameFilter(rows, (row) =>
  [row.label, row.service?.label, row.host, row.type].join(' '),
)
const matches = computed(() => new Set(filteredRows.value.map((row) => row.key)))
const { showDeleteDialog, deleting, confirmDelete, performDelete } = useAdminDelete({
  deleteItem: (entry) => deleteDownloader(entry.guid),
  errorContext: 'downloaders',
  refresh: refreshServices,
  onError: () => q.notify({ type: 'negative', message: t('adminDownloaders.deleteError') }),
})

function edit(row) {
  editor.value.open(row.entry ?? row.service, row.tunnel)
}
function sort(key) {
  descending.value = key === sortBy.value ? !descending.value : key === 'created_at'
  sortBy.value = key
}
function iconFor(row) {
  if (row.type === 'usenet_downloader') return 'mdi-server-network'
  if (row.type === 'torrent_downloader') return 'mdi-share-variant-outline'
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
  if (inventory.value.length <= 3) filter.value = ''
  loading.value = false
}
useAdminRefresh(() => refreshServices(inventory.value.length > 0), 30000, {
  immediate: true,
  enabled: () => !deleting.value && !loading.value && !showDeleteDialog.value,
})
</script>
<style scoped lang="scss">
.downloaders {
  --inset: clamp(14px, 3vw, 22px);
  :deep(.q-btn:not(.q-btn--round)) {
    border-radius: 9px;
  }
}
.tools {
  display: flex;
  align-items: center;
  gap: 12px;
}
.clients {
  display: grid;
  gap: 16px;
  grid-template-columns: minmax(0, 1fr);
}
.service-entry {
  background: var(--admin-panel, #101010);
  container: services / inline-size;
  min-width: 0;
  border-radius: 15px;
}
.tools {
  margin-bottom: 16px;
  .q-field {
    flex: 1;
    min-width: 0;
    max-width: 540px;
  }
  :deep(.q-field__control) {
    border-radius: 9px;
  }
}
.service {
  padding: 14px var(--inset);
  min-height: 74px;
  .q-item__section--avatar {
    padding: 0;
    min-width: 50px;
  }
  .q-item__section--side:last-child {
    padding-left: 8px;
  }
  .service-name {
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .name {
    font-weight: 550;
  }
  .name,
  .endpoint {
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .q-item__label {
    overflow-wrap: anywhere;
  }
  .service-icon {
    width: 38px;
    height: 38px;
    background: #77aeff18;
    color: #a3caff;
    border-radius: 11px;
  }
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
.downloader-menu {
  max-width: min(360px, 92vw);
  overflow-wrap: anywhere;
  .q-item__section--avatar {
    min-width: 36px;
  }
}
@container services (max-width: 360px) {
  .service {
    .q-item__section--avatar {
      min-width: 40px;
    }
    .service-icon {
      width: 31px;
      height: 31px;
    }
    .name,
    .adopt {
      font-size: 13px;
    }
    .adopt {
      padding-inline: 7px;
    }
    .status {
      font-size: 12px;
    }
  }
}
</style>
