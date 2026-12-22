<template>
  <q-dialog v-model="showAddDialog" persistent>
    <q-card flat bordered dark class="admin-card downloader-dialog">
      <q-card-section>
        <div class="text-h6">
          {{
            editMode ? $t('adminDownloaders.editDownloader') : $t('adminDownloaders.addDownloader')
          }}
        </div>
      </q-card-section>

      <q-card-section class="q-pt-none">
        <q-form ref="form" @submit="saveDownloader" class="client-form">
          <!-- Label Field (always present) -->
          <q-input
            outlined
            dark
            dense
            v-model.trim="downloaderForm.label"
            :label="$t('adminDownloaders.fields.label')"
            :hint="$t('adminDownloaders.fields.labelHint')"
            lazy-rules
            :rules="[(val) => (val && val.length > 0) || $t('adminDownloaders.fields.labelHint')]"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-label" />
            </template>
          </q-input>

          <!-- Downloader Type Selection -->
          <q-select
            outlined
            dark
            dense
            v-model="selectedDownloaderType"
            :options="downloaderTypeOptions"
            :label="$t('adminDownloaders.fields.downloaderType')"
            :hint="$t('adminDownloaders.fields.downloaderTypeHint')"
            option-value="domain"
            option-label="name"
            emit-value
            map-options
            :loading="loadingTypes"
            :disable="editMode"
            lazy-rules
            :rules="[(val) => !!val || $t('adminDownloaders.fields.downloaderTypeHint')]"
            @update:model-value="onDownloaderTypeChange"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-download" />
            </template>
            <template v-slot:option="scope">
              <q-item v-bind="scope.itemProps">
                <q-item-section>
                  <q-item-label>{{ scope.opt.name }}</q-item-label>
                  <q-item-label caption>{{ scope.opt.description }}</q-item-label>
                </q-item-section>
              </q-item>
            </template>
          </q-select>

          <!-- Dynamic Configuration Fields based on selected type's schema -->
          <div v-if="selectedDownloaderType && currentConfigSchema" class="client-form">
            <div
              v-for="(fieldSchema, fieldName) in currentConfigSchema.properties"
              :key="fieldName"
            >
              <!-- String fields (including URIs) -->
              <q-input
                v-if="fieldSchema.type === 'string' && fieldSchema.format !== 'password'"
                outlined
                dark
                dense
                v-model="downloaderForm.config[fieldName]"
                :label="getFieldLabel(fieldName, fieldSchema)"
                :hint="fieldSchema.description"
                :type="fieldSchema.format === 'uri' ? 'url' : 'text'"
                :rules="getFieldRules(fieldName, fieldSchema)"
              >
                <template v-slot:prepend>
                  <q-icon :name="getFieldIcon(fieldName, fieldSchema)" />
                </template>
              </q-input>

              <!-- Password fields -->
              <q-input
                v-else-if="fieldSchema.type === 'string' && fieldSchema.format === 'password'"
                outlined
                dark
                dense
                v-model="downloaderForm.config[fieldName]"
                :label="getFieldLabel(fieldName, fieldSchema)"
                :hint="fieldSchema.description"
                type="password"
                :rules="getFieldRules(fieldName, fieldSchema)"
              >
                <template v-slot:prepend>
                  <q-icon name="mdi-key" />
                </template>
              </q-input>

              <!-- Number fields -->
              <q-input
                v-else-if="fieldSchema.type === 'number' || fieldSchema.type === 'integer'"
                outlined
                dark
                dense
                v-model.number="downloaderForm.config[fieldName]"
                :label="getFieldLabel(fieldName, fieldSchema)"
                :hint="fieldSchema.description"
                type="number"
                :rules="getFieldRules(fieldName, fieldSchema)"
              >
                <template v-slot:prepend>
                  <q-icon name="mdi-numeric" />
                </template>
              </q-input>

              <!-- Boolean fields -->
              <q-toggle
                v-else-if="fieldSchema.type === 'boolean'"
                v-model="downloaderForm.config[fieldName]"
                :label="getFieldLabel(fieldName, fieldSchema)"
              />
            </div>
          </div>

          <!-- Legacy SSL fields (if not in schema) -->
          <div v-if="selectedDownloaderType && !hasSchemaField('ssl')">
            <q-toggle v-model="downloaderForm.ssl" :label="$t('adminDownloaders.fields.useSSL')" />
          </div>

          <div v-if="selectedDownloaderType && !hasSchemaField('verify_ssl')">
            <q-toggle
              v-model="downloaderForm.verify_ssl"
              :label="$t('adminDownloaders.fields.verifySSL')"
            />
          </div>
        </q-form>
      </q-card-section>

      <q-card-actions align="right" class="q-pa-md">
        <q-btn
          flat
          no-caps
          :label="$t('adminDownloaders.fields.cancel')"
          :disable="saving"
          @click="cancelEdit"
        />
        <q-btn
          unelevated
          color="primary"
          no-caps
          :label="$t('adminDownloaders.fields.save')"
          @click="form.submit()"
          :loading="saving"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { ref, computed } from 'vue'
import {
  getDownloaderTypes,
  createDownloader,
  updateDownloader,
} from 'src/services/acquisitionAdminService'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { logger } from 'src/utils/logger'
const { t } = useI18n()
const $q = useQuasar()
const emit = defineEmits(['saved'])
const form = ref(null)
const saving = ref(false)
const loadingTypes = ref(false)
const showAddDialog = ref(false)
const editMode = ref(false)

const downloaderTypes = ref([])
const selectedDownloaderType = ref(null)

const downloaderForm = ref({
  label: '',
  config: {},
  ssl: false,
  verify_ssl: true,
})

const downloaderTypeOptions = computed(() => {
  return downloaderTypes.value.map((type) => ({
    domain: type.domain,
    name: type.name,
    description: type.description,
    config_schema: type.config_schema,
  }))
})

const currentConfigSchema = computed(() => {
  if (!selectedDownloaderType.value) return null
  const type = downloaderTypes.value.find((t) => t.domain === selectedDownloaderType.value)
  if (type?.config_schema?.properties?.base_url) return type.config_schema
  return {
    required: ['base_url'],
    properties: {
      base_url: { type: 'string', format: 'uri' },
      ...(['sabnzbd', 'deluge'].includes(selectedDownloaderType.value)
        ? { api_key: { type: 'string', format: 'password' } }
        : {}),
    },
  }
})

// Load available downloader types
async function loadDownloaderTypes() {
  loadingTypes.value = true
  try {
    downloaderTypes.value = await getDownloaderTypes()
  } catch (error) {
    logger.error('Failed to load downloader types:', error)
    $q.notify({
      type: 'negative',
      message: error?.response?.data?.detail || t('adminDownloaders.errorLoadTypes'),
    })
  } finally {
    loadingTypes.value = false
  }
}

// Helper functions for dynamic field rendering
function getFieldLabel(fieldName) {
  if (fieldName === 'base_url') return 'URL *'
  if (fieldName === 'api_key') return t('setupGuide.downloaderKey')
  // Convert snake_case to Title Case
  const label = fieldName
    .split('_')
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ')

  const isRequired = currentConfigSchema.value?.required?.includes(fieldName)
  return isRequired ? `${label} *` : label
}

function getFieldIcon(fieldName, fieldSchema) {
  if (fieldSchema.format === 'uri') return 'mdi-link'
  if (fieldName.includes('url')) return 'mdi-link'
  if (fieldName.includes('host')) return 'mdi-server'
  if (fieldName.includes('port')) return 'mdi-ethernet'
  if (fieldName.includes('path')) return 'mdi-folder'
  if (fieldName.includes('key') || fieldName.includes('password')) return 'mdi-key'
  return 'mdi-form-textbox'
}

function getFieldRules(fieldName, fieldSchema) {
  const rules = []
  if (fieldName === 'base_url')
    rules.push((value) => {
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
        /* incomplete URL */
      }
      return t('setupGuide.downloaderUrl')
    })
  const isRequired = currentConfigSchema.value?.required?.includes(fieldName)

  if (isRequired) {
    rules.push(
      (val) =>
        (val !== null && val !== undefined && val !== '') ||
        `${getFieldLabel(fieldName, fieldSchema)} is required`,
    )
  }

  if (fieldSchema.minLength) {
    rules.push(
      (val) =>
        !val || val.length >= fieldSchema.minLength || `Minimum length is ${fieldSchema.minLength}`,
    )
  }

  if (fieldSchema.maxLength) {
    rules.push(
      (val) =>
        !val || val.length <= fieldSchema.maxLength || `Maximum length is ${fieldSchema.maxLength}`,
    )
  }

  if (fieldSchema.minimum !== undefined) {
    rules.push(
      (val) =>
        val === '' || val >= fieldSchema.minimum || `Minimum value is ${fieldSchema.minimum}`,
    )
  }

  if (fieldSchema.maximum !== undefined) {
    rules.push(
      (val) =>
        val === '' || val <= fieldSchema.maximum || `Maximum value is ${fieldSchema.maximum}`,
    )
  }

  return rules
}

function hasSchemaField(fieldName) {
  return currentConfigSchema.value?.properties?.[fieldName] !== undefined
}

function onDownloaderTypeChange() {
  // Reset config when type changes
  downloaderForm.value.config = {}

  // Initialize config with default values
  if (currentConfigSchema.value?.properties) {
    Object.entries(currentConfigSchema.value.properties).forEach(([key, schema]) => {
      if (schema.default !== undefined) {
        downloaderForm.value.config[key] = schema.default
      } else if (schema.type === 'boolean') {
        downloaderForm.value.config[key] = false
      } else if (schema.type === 'number' || schema.type === 'integer') {
        downloaderForm.value.config[key] = schema.minimum || 0
      } else {
        downloaderForm.value.config[key] = ''
      }
    })
  }
}

function open(row = {}) {
  editMode.value = !!row.guid
  selectedDownloaderType.value = row.type || null
  downloaderForm.value = {
    guid: row.guid,
    label: row.label || '',
    config: { base_url: row.host || '' },
    ssl: row.ssl ?? false,
    verify_ssl: row.verify_ssl ?? true,
  }
  showAddDialog.value = true
  loadDownloaderTypes()
}
defineExpose({ open })

function cancelEdit() {
  showAddDialog.value = false
  editMode.value = false
  selectedDownloaderType.value = null
  downloaderForm.value = {
    label: '',
    config: {},
    ssl: false,
    verify_ssl: true,
  }
}

async function saveDownloader() {
  saving.value = true
  try {
    const payload = {
      label: downloaderForm.value.label,
      type: selectedDownloaderType.value,
      host: downloaderForm.value.config.base_url.trim().replace(/\/+$/, ''),
      ssl: downloaderForm.value.ssl,
      verify_ssl: downloaderForm.value.verify_ssl,
    }

    if (downloaderForm.value.config.api_key) {
      payload.api_key = downloaderForm.value.config.api_key
    }

    if (editMode.value) {
      await updateDownloader(downloaderForm.value.guid, payload)
    } else {
      await createDownloader(payload)
    }

    emit('saved')
    cancelEdit()
  } catch (error) {
    logger.error('Error saving downloader:', error.response?.status)
    $q.notify({
      type: 'negative',
      message: t('adminDownloaders.errorSave'),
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
