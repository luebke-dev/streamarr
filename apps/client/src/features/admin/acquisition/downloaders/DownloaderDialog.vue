<template>
  <q-dialog v-model="visible" persistent>
    <q-card flat bordered dark class="admin-card downloader-dialog">
      <q-card-section class="text-h6">
        {{
          t(
            guid || needsSetup
              ? 'adminDownloaders.editDownloader'
              : 'adminDownloaders.addDownloader',
          )
        }}
      </q-card-section>
      <q-form @submit="saveDownloader">
        <q-card-section class="client-form q-pt-none">
          <q-input
            v-model.trim="label"
            :readonly="saving"
            outlined
            dark
            dense
            :label="t('adminDownloaders.fields.label')"
            :hint="t('adminDownloaders.fields.labelHint')"
            lazy-rules
            :rules="[(val) => !!val || t('adminDownloaders.fields.labelHint')]"
          >
            <template #prepend><q-icon name="mdi-label" /></template>
          </q-input>

          <div v-if="tunnel" class="service-info">
            <span>{{ selectedType?.name }}</span>
            <span>{{ host }}</span>
          </div>
          <q-select
            v-else
            v-model="type"
            @update:model-value="selectType"
            outlined
            dark
            dense
            :options="types"
            :label="t('adminDownloaders.fields.downloaderType')"
            option-value="domain"
            option-label="name"
            emit-value
            map-options
            :loading="loadingTypes"
            :disable="!!guid || loadingTypes || saving"
            lazy-rules
            :rules="[() => !!selectedType || t('adminDownloaders.fields.downloaderTypeHint')]"
          >
            <template #prepend><q-icon name="mdi-download" /></template>
            <template #option="scope">
              <q-item v-bind="scope.itemProps">
                <q-item-section>
                  <q-item-label>{{ scope.opt.name }}</q-item-label>
                  <q-item-label caption>{{ scope.opt.description }}</q-item-label>
                </q-item-section>
              </q-item>
            </template>
          </q-select>

          <p v-if="type === 'ytdlp_downloader'" class="service-info q-mb-none">
            {{ t('adminDownloaders.youtubeUsage') }}
          </p>
          <q-input
            v-if="!tunnel && !selectedType?.fixed_host"
            v-model.trim="host"
            :readonly="saving"
            type="url"
            outlined
            dark
            dense
            label="URL *"
            lazy-rules
            :rules="[validateHost]"
          >
            <template #prepend><q-icon name="mdi-link" /></template>
          </q-input>

          <q-toggle
            v-if="ssl"
            v-model="verifySsl"
            :disable="saving"
            :label="t('adminDownloaders.fields.verifySSL')"
          />
          <UsenetProvider
            v-if="visible && tunnel?.target === 'usenet'"
            ref="provider"
            :disabled="saving"
          />
          <DownloaderWireGuard
            v-if="visible && tunnel"
            :key="tunnel.target"
            ref="vpn"
            :tunnel="tunnel"
            :disabled="saving"
          />
        </q-card-section>
        <q-card-actions align="right" class="q-pa-md">
          <q-btn
            flat
            no-caps
            :label="t('adminDownloaders.fields.cancel')"
            :disable="saving"
            @click="visible = false"
          />
          <q-btn
            type="submit"
            unelevated
            color="primary"
            no-caps
            :label="t('adminDownloaders.fields.save')"
            :disable="!canSave"
            :loading="saving"
          />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, ref, shallowRef } from 'vue'
import DownloaderWireGuard from 'src/features/admin/acquisition/downloaders/DownloaderWireGuard.vue'
import UsenetProvider from 'src/features/admin/acquisition/downloaders/UsenetProvider.vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import {
  createDownloader,
  getDownloaderTypes,
  updateDownloader,
} from 'src/features/admin/acquisition/acquisitionAdminService'

const { t } = useI18n()
const q = useQuasar()
const emit = defineEmits(['saved'])
const visible = ref(false)
const saving = ref(false)
const loadingTypes = ref(false)
const tunnel = shallowRef(null)
const vpn = ref(null)
const provider = ref(null)
const needsSetup = ref(false)
const originalLabel = ref('')
const types = ref([])
const guid = ref(null)
const label = ref('')
const type = ref(null)
const host = ref('')
const verifySsl = ref(true)
const selectedType = computed(() => types.value.find((entry) => entry.domain === type.value))
const endpoint = computed(() => selectedType.value?.fixed_host || host.value)
const ssl = computed(() => /^https:/i.test(endpoint.value))
function selectType(value) {
  const match = types.value.find((row) => row.domain === value)
  if (match?.fixed_host && !label.value) label.value = match.name
}
const renamed = computed(() => originalLabel.value !== label.value)
const updateRecord = computed(() => {
  if (guid.value) return !tunnel.value || renamed.value
  // An unconfigured service can store a VPN before it has NNTP credentials.
  return !needsSetup.value || provider.value?.changed
})
const canSave = computed(() => {
  if (!selectedType.value || saving.value) return false
  if (!tunnel.value) return true
  if (tunnel.value.target === 'usenet' && !provider.value?.ready) return false
  if (!tunnel.value.status)
    return !!guid.value && renamed.value && !vpn.value?.changed && !provider.value?.changed
  if (!updateRecord.value && renamed.value) return false
  return vpn.value?.ready && (updateRecord.value || vpn.value.changed || provider.value?.changed)
})

function validateHost(value) {
  try {
    const url = new URL(value)
    if (
      ['http:', 'https:'].includes(url.protocol) &&
      !url.username &&
      !url.password &&
      !url.search &&
      !url.hash
    )
      return true
  } catch {
    // The address is incomplete.
  }
  return t('setupGuide.downloaderUrl')
}

function configuration() {
  return {
    label: label.value,
    type: type.value,
    host: endpoint.value.replace(/\/+$/, ''),
    ssl: ssl.value,
    verify_ssl: !ssl.value || verifySsl.value,
  }
}

async function open(row = {}, connection = null) {
  tunnel.value = connection
  needsSetup.value = !!connection && !row.guid && row.ready === false
  guid.value = row.guid
  label.value = row.label || ''
  type.value = row.type || null
  host.value = row.host || ''
  verifySsl.value = row.verify_ssl ?? true
  originalLabel.value = label.value
  visible.value = true
  connection?.refresh()
  if (loadingTypes.value) return
  loadingTypes.value = true
  types.value = []
  try {
    types.value = await getDownloaderTypes()
  } catch {
    q.notify({ type: 'negative', message: t('adminDownloaders.errorLoadTypes') })
  } finally {
    loadingTypes.value = false
  }
}
defineExpose({ open })

async function saveRecord() {
  const payload = configuration()
  if (guid.value) {
    await updateDownloader(guid.value, payload)
  } else {
    const created = await createDownloader(payload)
    guid.value = created.guid
  }
  originalLabel.value = payload.label
}

async function saveDownloader() {
  if (!canSave.value) return
  const changeVpn = vpn.value?.changed
  const allowDirect = vpn.value?.needsConfirmation
  const protect = changeVpn && !allowDirect
  const changeProvider = provider.value?.changed
  const writeRecord = updateRecord.value
  saving.value = true
  try {
    // Protect new NNTP traffic first and only allow direct traffic after all
    // other writes succeed. Each successful step clears its own dirty state.
    if (protect && !(await vpn.value.apply())) return
    if (changeProvider) {
      if (!(await provider.value.apply())) {
        if (protect)
          q.notify({ type: 'warning', message: t('adminDownloaders.wireguard.vpnSaved') })
        return
      }
      needsSetup.value = false
    }
    if (writeRecord) await saveRecord()
    if (changeVpn && allowDirect && !(await vpn.value.apply())) {
      if (writeRecord || changeProvider) {
        emit('saved')
        q.notify({ type: 'warning', message: t('adminDownloaders.wireguard.recordSaved') })
      }
      return
    }
    emit('saved')
    visible.value = false
  } catch {
    if (changeProvider) emit('saved')
    q.notify({
      type: changeProvider || protect ? 'warning' : 'negative',
      message: t(
        changeProvider
          ? 'setupGuide.providerSaved'
          : protect
            ? 'adminDownloaders.wireguard.vpnSaved'
            : 'adminDownloaders.errorSave',
      ),
    })
  } finally {
    saving.value = false
  }
}
</script>
<style scoped lang="scss">
.downloader-dialog {
  width: 540px;
  max-width: 94vw;
  max-height: 92dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  form {
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .q-card__actions {
    border-top: 1px solid #ffffff15;
  }
  overflow-wrap: anywhere;
  background: #101010;
  :deep(.q-field__control),
  .q-btn {
    border-radius: 9px;
  }
  :deep(.q-field__bottom) {
    position: static;
    padding: 6px 2px 0;
  }
  :deep(.q-field--with-bottom) {
    padding-bottom: 0;
  }
}
.client-form {
  display: grid;
  overflow-y: auto;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
.service-info {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 2px 12px;
  font-size: 13px;
  color: #b8bdc6;
}
</style>
