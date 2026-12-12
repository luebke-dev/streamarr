<template>
  <q-page padding>
    <div class="q-pa-md" style="max-width: 800px; margin: 0 auto">
      <div class="text-h4 q-mb-md">{{ $t('adminLibrary.createLibrary') }}</div>

      <q-form @submit="createLibrary" class="q-gutter-md">
        <!-- Library Name -->
        <q-input
          v-model.trim="library.name"
          :label="$t('adminLibrary.libraryName')"
          :hint="$t('adminLibrary.libraryNameHint')"
          outlined
          required
          :rules="[(val) => !!val || $t('adminLibrary.libraryNameRequired')]"
        />

        <!-- Library Type -->
        <q-select
          v-model="library.type"
          :options="libraryTypes"
          :label="$t('adminLibrary.libraryType')"
          :hint="$t('adminLibrary.libraryTypeHint')"
          outlined
          required
          emit-value
          map-options
          :loading="loadingLibraryTypes"
          :rules="[(val) => !!val || $t('adminLibrary.libraryTypeRequired')]"
        >
          <template v-slot:prepend>
            <q-icon :name="getLibraryIcon(library.type)" />
          </template>
        </q-select>

        <!-- Plugin Selection -->
        <q-select
          v-model="library.plugin_id"
          :options="availablePlugins"
          :label="$t('adminLibrary.libraryPlugin')"
          :hint="$t('adminLibrary.libraryPluginHint')"
          outlined
          required
          emit-value
          map-options
          :loading="loadingPlugins"
          :disable="!library.type"
          :rules="[(val) => !!val || $t('adminLibrary.libraryPluginRequired')]"
        >
          <template v-slot:prepend>
            <q-icon name="mdi-puzzle" />
          </template>
        </q-select>

        <!-- Metadata Provider Selection -->
        <q-select
          v-model="library.metadata_provider"
          :options="availableMetadataProviders"
          :label="$t('adminLibrary.metadataProvider')"
          :hint="$t('adminLibrary.metadataProviderHint')"
          outlined
          emit-value
          map-options
          :loading="loadingMetadataProviders"
          :disable="!library.type"
          clearable
        >
          <template v-slot:prepend>
            <q-icon name="mdi-cloud-search" />
          </template>
          <template v-slot:no-option>
            <q-item>
              <q-item-section class="text-grey">
                {{ $t('adminLibrary.noMetadataProvidersAvailable') }}
              </q-item-section>
            </q-item>
          </template>
          <template v-slot:option="scope">
            <q-item v-bind="scope.itemProps">
              <q-item-section>
                <q-item-label>{{ scope.opt.label }}</q-item-label>
                <q-item-label caption>{{ scope.opt.description }}</q-item-label>
              </q-item-section>
              <q-item-section side>
                <q-badge
                  v-if="!scope.opt.configured"
                  color="orange"
                  :label="$t('adminLibrary.notConfigured')"
                />
              </q-item-section>
            </q-item>
          </template>
        </q-select>

        <q-select
          v-if="folders.length"
          v-model="library.path"
          :options="folders.map((item) => item.path)"
          outlined
          :label="$t('setupGuide.folders')"
        />
        <!-- Library Path -->
        <q-input
          v-model.trim="library.path"
          :label="$t('adminLibrary.libraryPath')"
          :hint="$t('adminLibrary.libraryPathHint')"
          outlined
          required
          :rules="[(val) => !!val || $t('adminLibrary.libraryPathRequired')]"
        >
          <template v-slot:prepend>
            <q-icon name="mdi-folder" />
          </template>
          <template v-slot:append>
            <q-btn flat dense icon="mdi-information" color="info" @click="showPathInfo">
              <q-tooltip>{{ $t('adminLibrary.pathInfoTooltip') }}</q-tooltip>
            </q-btn>
          </template>
        </q-input>

        <!-- Description -->
        <q-input
          v-model="library.description"
          :label="$t('adminLibrary.libraryDescription')"
          :hint="$t('adminLibrary.libraryDescriptionHint')"
          outlined
          type="textarea"
          rows="3"
        />

        <!-- Enabled Toggle -->
        <q-toggle
          v-model="library.enabled"
          :label="$t('adminLibrary.libraryEnabled')"
          color="positive"
        />

        <FormBanner v-if="saveError" role="alert" :message="saveError" />
        <!-- Action Buttons -->
        <div class="row q-gutter-sm">
          <q-btn
            type="submit"
            color="primary"
            :label="$t('common.create')"
            :loading="saving"
            icon="mdi-plus"
          />
          <q-btn
            flat
            color="grey-7"
            :label="$t('common.cancel')"
            @click="$router.back()"
            :disable="saving"
          />
        </div>
      </q-form>
    </div>
  </q-page>
</template>

<script setup>
import { ref, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import {
  libraryFolders,
  getLibraryTypes,
  getLibraryPlugins,
  getLibraryMetadataProviders,
  createLibrary as createLibraryRequest,
} from 'src/services/libraryAdminService'
import FormBanner from 'src/components/FormBanner.vue'
import { logger } from 'src/utils/logger'

const router = useRouter()
const route = useRoute()
const folders = ref([])
const $q = useQuasar()
const { t } = useI18n()

const library = ref({
  name: '',
  type: '',
  plugin_id: '',
  metadata_provider: '',
  path: '',
  description: '',
  enabled: true,
})

const saving = ref(false)
const saveError = ref('')
const loadingPlugins = ref(false)
const loadingMetadataProviders = ref(false)
const plugins = ref([])
const metadataProviders = ref([])

const availablePlugins = computed(() => {
  if (!library.value.type) return []

  return plugins.value
    .filter((p) => p.library_type.toUpperCase() === library.value.type)
    .map((p) => ({
      label: `${p.name} (${p.version})`,
      value: p.id,
      description: p.description,
    }))
})

const availableMetadataProviders = computed(() => {
  if (!library.value.type) return []

  return metadataProviders.value
    .filter((p) => p.supported_media_types && p.supported_media_types.includes(library.value.type))
    .map((p) => ({
      label: `${p.name}`,
      value: p.domain,
      description: p.description,
      configured: p.configured,
    }))
})

// Watch for type changes to load plugins
watch(
  () => library.value.type,
  async (newType, oldType) => {
    if (newType) {
      if (route.query.setup === 'libraries') {
        const previous = libraryTypes.value.find((item) => item.value === oldType)
        const selected = libraryTypes.value.find((item) => item.value === newType)
        if (!library.value.name || library.value.name === previous?.label)
          library.value.name = selected?.label || ''
      }
      selectDefaultFolder(newType)
      saveError.value = ''
      plugins.value = []
      metadataProviders.value = []
      library.value.plugin_id = '' // Reset plugin selection
      library.value.metadata_provider = '' // Reset metadata provider selection
      await Promise.all([loadPlugins(newType), loadMetadataProviders(newType)])
    }
  },
)

async function loadPlugins(type) {
  loadingPlugins.value = true
  try {
    const rows = await getLibraryPlugins(type)
    if (library.value.type !== type) return
    plugins.value = rows

    // Auto-select if only one plugin available
    if (plugins.value.length === 1) {
      library.value.plugin_id = plugins.value[0].id
    }
  } catch (error) {
    logger.error('Failed to load plugins:', error)
    if (library.value.type === type) saveError.value = t('setupGuide.loadTypesFailed')
  } finally {
    if (library.value.type === type) loadingPlugins.value = false
  }
}

async function loadMetadataProviders(type) {
  loadingMetadataProviders.value = true
  try {
    const data = await getLibraryMetadataProviders(type)
    if (library.value.type !== type) return
    metadataProviders.value = data.metadata_providers || []

    // Auto-select if only one provider available and configured
    const configuredProviders = metadataProviders.value.filter((p) => p.configured)
    if (configuredProviders.length === 1) {
      library.value.metadata_provider = configuredProviders[0].domain
    }
  } catch (error) {
    logger.error('Failed to load metadata providers:', error)
  } finally {
    if (library.value.type === type) loadingMetadataProviders.value = false
  }
}

// Load available library types from API
const libraryTypes = ref([])
const loadingLibraryTypes = ref(false)

async function loadLibraryTypes() {
  loadingLibraryTypes.value = true
  try {
    const data = await getLibraryTypes()
    libraryTypes.value = data.map((type) => ({
      label: type.label,
      value: type.type,
      description: type.description,
      icon: getLibraryIcon(type.type),
    }))
    if (
      route.query.setup === 'libraries' &&
      !library.value.type &&
      data.some((row) => row.type === route.query.type)
    ) {
      library.value.type = route.query.type
    }
  } catch (error) {
    logger.error('Failed to load library types:', error)
    saveError.value = t('setupGuide.loadTypesFailed')
  } finally {
    loadingLibraryTypes.value = false
  }
}

function getLibraryIcon(type) {
  const icons = {
    MOVIES: 'mdi-movie',
    SHOWS: 'mdi-television',
    GAMES: 'mdi-gamepad-variant',
    MUSIC: 'mdi-music',
    BOOKS: 'mdi-book',
    AUDIOBOOKS: 'mdi-book-music',
  }
  return icons[type] || 'mdi-folder'
}

function showPathInfo() {
  $q.dialog({
    title: t('adminLibrary.pathInfo'),
    message: t('adminLibrary.pathInfoMessage'),
    html: true,
  })
}

async function createLibrary() {
  if (saving.value) return
  saveError.value = ''
  saving.value = true
  try {
    const { metadata_provider, ...payload } = library.value
    if (metadata_provider) payload.settings = { metadata_providers: [metadata_provider] }
    await createLibraryRequest(payload)
    if (route.query.setup === 'libraries') return router.replace('/admin/setup?step=libraries')

    // Redirect to library settings page (convert type to lowercase for URL)
    router.push(`/admin/libraries/${library.value.type.toLowerCase()}`)
  } catch (error) {
    logger.error('Failed to create library:', error)

    const detail = error.response?.data?.detail
    saveError.value =
      error.response?.status === 409
        ? t('adminLibrary.duplicateLibraryTypeHint', { type: library.value.type })
        : typeof detail === 'string' && detail
          ? detail
          : t('adminLibrary.createLibraryError')
  } finally {
    saving.value = false
  }
}

function selectDefaultFolder(type) {
  const root = folders.value.find((item) => item.key === type.toLowerCase() + '_library')
  if (
    root &&
    (!library.value.path || folders.value.some((item) => item.path === library.value.path))
  )
    library.value.path = root.path
}

// Load library types on mount
onMounted(() => {
  libraryFolders()
    .then((rows) => {
      folders.value = rows
      if (library.value.type) selectDefaultFolder(library.value.type)
    })
    .catch(() => {})
  loadLibraryTypes()
})
</script>
