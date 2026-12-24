<template>
  <q-dialog v-model="visible" persistent>
    <q-card flat bordered dark class="admin-card downloader-dialog">
      <q-card-section class="text-h6">
        {{ t(guid ? 'adminDownloaders.editDownloader' : 'adminDownloaders.addDownloader') }}
      </q-card-section>
      <q-form @submit="saveDownloader">
        <q-card-section class="client-form q-pt-none">
          <q-input
            v-model.trim="label"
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

          <q-select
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
            :disable="!!guid || loadingTypes"
            lazy-rules
            :rules="[() => supported || t('adminDownloaders.fields.downloaderTypeHint')]"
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
            v-model.trim="host"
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
            :label="t('adminDownloaders.fields.verifySSL')"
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
            :disable="!supported"
            :loading="saving"
          />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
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
const types = ref([])
const guid = ref(null)
const label = ref('')
const type = ref(null)
const host = ref('')
const verifySsl = ref(true)
const ssl = computed(() => /^https:/i.test(host.value))
const supported = computed(() => types.value.some((entry) => entry.domain === type.value))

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

async function open(row = {}) {
  guid.value = row.guid
  label.value = row.label || ''
  type.value = row.type || null
  host.value = row.host || ''
  verifySsl.value = row.verify_ssl ?? true
  visible.value = true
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
  if (!supported.value || saving.value) return
  saving.value = true
  try {
    const payload = {
      label: label.value,
      type: type.value,
      host: host.value.replace(/\/+$/, ''),
      ssl: ssl.value,
      verify_ssl: !ssl.value || verifySsl.value,
    }
    if (guid.value) {
      await updateDownloader(guid.value, payload)
    } else {
      await createDownloader(payload)
    }
    emit('saved')
    visible.value = false
  } catch {
    q.notify({ type: 'negative', message: t('adminDownloaders.errorSave') })
  } finally {
    saving.value = false
  }
}
</script>
<style scoped lang="scss">
.downloader-dialog {
  width: 540px;
  max-width: 94vw;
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
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
</style>
