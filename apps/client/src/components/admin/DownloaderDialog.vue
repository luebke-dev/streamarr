<template>
  <q-dialog v-model="visible" persistent>
    <q-card flat bordered dark class="admin-card downloader-dialog">
      <q-card-section class="text-h6">
        {{
          t(
            guid || profileOnly
              ? 'adminDownloaders.editDownloader'
              : 'adminDownloaders.addDownloader',
          )
        }}
      </q-card-section>
      <q-form @submit="saveDownloader">
        <q-card-section class="client-form q-pt-none">
          <q-input
            v-model.trim="label"
            :readonly="profileOnly || saving"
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

          <q-input
            v-if="!tunnel"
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
          <DownloaderWireGuard
            v-if="visible && tunnel"
            :key="tunnel.profile"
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
import DownloaderWireGuard from 'src/components/admin/DownloaderWireGuard.vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import {
  createDownloader,
  getDownloaderTypes,
  updateDownloader,
} from 'src/services/acquisitionAdminService'

const { t } = useI18n()
const q = useQuasar()
const emit = defineEmits(['saved'])
const visible = ref(false)
const saving = ref(false)
const loadingTypes = ref(false)
const tunnel = shallowRef(null)
const vpn = ref(null)
const profileOnly = ref(false)
const originalLabel = ref('')
const types = ref([])
const guid = ref(null)
const label = ref('')
const type = ref(null)
const host = ref('')
const verifySsl = ref(true)
const ssl = computed(() => /^https:/i.test(host.value))
const selectedType = computed(() => types.value.find((entry) => entry.domain === type.value))
const updateRecord = computed(
  () => !profileOnly.value && (!guid.value || !tunnel.value || originalLabel.value !== label.value),
)
const canSave = computed(() => {
  if (!selectedType.value || saving.value) return false
  if (!tunnel.value) return true
  if (!tunnel.value.status) return !!guid.value && updateRecord.value && !vpn.value?.changed
  return vpn.value?.ready && (updateRecord.value || vpn.value.changed)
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
    host: host.value.replace(/\/+$/, ''),
    ssl: ssl.value,
    verify_ssl: !ssl.value || verifySsl.value,
  }
}

async function open(row = {}, connection = null) {
  tunnel.value = connection
  profileOnly.value = !!connection && !row.guid && row.ready === false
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

async function saveDownloader() {
  if (!canSave.value) return
  const payload = configuration()
  const writeRecord = updateRecord.value
  const changeVpn = vpn.value?.changed
  const allowDirect = vpn.value?.needsConfirmation
  saving.value = true
  try {
    // Enable protection before registration. A failed metadata update must
    // never disable an existing tunnel, so opt-out is always applied last.
    if (changeVpn && !allowDirect && !(await vpn.value.apply())) return
    if (writeRecord) {
      if (guid.value) {
        await updateDownloader(guid.value, payload)
      } else {
        const created = await createDownloader(payload)
        guid.value = created.guid
      }
      originalLabel.value = payload.label
    }
    if (changeVpn && allowDirect && !(await vpn.value.apply())) {
      if (writeRecord) {
        emit('saved')
        q.notify({ type: 'warning', message: t('adminDownloaders.wireguard.recordSaved') })
      }
      return
    }
    emit('saved')
    visible.value = false
  } catch {
    q.notify({
      type: 'negative',
      message: t(
        changeVpn && !allowDirect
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
