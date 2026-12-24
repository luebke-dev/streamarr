<template>
  <component :is="embedded ? 'div' : QPage" :class="{ 'admin-config': !embedded }">
    <q-card flat dark :bordered="!embedded" class="admin-card indexer-panel">
      <q-card-section v-if="embedded" class="text-h6">{{ t(tKey + '.title') }}</q-card-section>
      <q-linear-progress v-if="loading" indeterminate :aria-label="t('editIndexer.loadingData')" />
      <template v-else>
        <ol ref="steps" class="steps" tabindex="-1">
          <li
            v-for="(label, n) in ['connectionStep', 'categoriesStep']"
            :key="label"
            :aria-current="step === n + 1 ? 'step' : null"
          >
            <q-icon
              v-if="n === 0 && step === 2"
              name="mdi-check-circle"
              color="teal-4"
              size="21px"
            />
            <span v-else>{{ n + 1 }}</span>{{ t('editIndexer.' + label) }}
          </li>
        </ol>
        <q-form
          v-if="step === 1"
          ref="stepOneForm"
          class="connection"
          @submit.prevent="testConnection"
        >
          <q-card-section class="connection-fields">
            <q-input
              outlined
              dense
              hide-bottom-space
              v-model.trim="indexerForm.label"
              :disable="busy"
              :label="t(tKey + '.name')"
              lazy-rules
              :rules="[(value) => !!value || t('editIndexer.nameRequired')]"
            >
              <template #prepend><q-icon name="mdi-label-outline" /></template>
            </q-input>
            <q-select
              outlined
              dense
              v-model="indexerForm.type"
              :disable="busy"
              :options="indexerTypes"
              :label="t(tKey + '.type')"
              emit-value
              map-options
            />
            <q-input
              outlined
              dense
              hide-bottom-space
              v-model.trim="indexerForm.host"
              :disable="busy"
              :label="t(tKey + '.hostUrl')"
              :placeholder="t(tKey + '.hostHint')"
              autocapitalize="off"
              autocomplete="off"
              lazy-rules
              :rules="[(value) => !!value || t('editIndexer.urlRequired')]"
            >
              <template #prepend><q-icon name="mdi-server-network" /></template>
            </q-input>
            <q-input
              outlined
              dense
              hide-bottom-space
              :disable="busy"
              v-model="indexerForm.api_key"
              :label="t(tKey + '.apiKey')"
              :type="showApiKey ? 'text' : 'password'"
              :hint="apiKeyHint"
              autocomplete="new-password"
              spellcheck="false"
              autocapitalize="off"
              lazy-rules
              :rules="apiKeyRules"
            >
              <template #prepend><q-icon name="mdi-key-outline" /></template>
              <template #append>
                <q-btn
                  type="button"
                  round
                  dense
                  flat
                  :icon="showApiKey ? 'mdi-eye-off' : 'mdi-eye'"
                  :aria-label="t(showApiKey ? 'adminIndexers.hideKey' : 'adminIndexers.showKey')"
                  @click="showApiKey = !showApiKey"
                />
              </template>
            </q-input>
            <div class="switches">
              <q-toggle
                v-for="field in switches"
                :key="field.key"
                v-model="indexerForm[field.key]"
                :disable="busy || (field.key === 'rss_enabled' && !supportsRss)"
                :label="t('editIndexer.' + field.label)"
              />
            </div>
            <q-input
              outlined
              dense
              hide-bottom-space
              class="priority"
              type="number"
              :disable="busy"
              v-model.number="indexerForm.priority"
              :label="t('editIndexer.priority')"
              :rules="[(value) => Number.isInteger(value) || t('adminIndexers.invalidPriority')]"
            />
            <div v-if="lastRssSyncAt" class="text-caption text-grey-5">
              {{ t('adminIndexers.lastRssPoll') }} · {{ formatTime(lastRssSyncAt) }}
            </div>
            <q-banner
              v-if="connectionResult && !connectionResult.connected"
              rounded
              role="alert"
              class="bg-grey-10 text-red-3"
            >
              {{ connectionResult.error || t(tKey + '.connectionFailed') }}
            </q-banner>
          </q-card-section>
          <q-card-actions class="form-actions">
            <q-btn
              type="submit"
              color="primary"
              unelevated
              no-caps
              :icon="connectionResult?.connected ? 'mdi-arrow-right' : 'mdi-connection'"
              :loading="testingConnection"
              :label="
                t(tKey + (connectionResult?.connected ? '.nextCategories' : '.testConnection'))
              "
            />
            <q-btn
              v-if="isEditMode && !connectionResult?.connected"
              type="button"
              flat
              no-caps
              :disable="busy"
              :label="t('editIndexer.continueWithoutTest')"
              @click="skipTest"
            />
            <q-btn
              type="button"
              flat
              no-caps
              color="grey-4"
              :disable="busy"
              :label="t('common.cancel')"
              @click="leave"
            />
          </q-card-actions>
        </q-form>
        <template v-else>
          <q-card-section class="category-picker">
            <div v-if="connectionResult?.connected" class="text-teal-3" role="status">
              {{ t(tKey + '.connectionSuccess', { count: availableCount }) }}
            </div>
            <div v-if="!groups.length" class="text-grey-5">
              {{ t('createIndexer.noCategories') }}
            </div>
            <section v-for="group in groups" :key="group.key">
              <h3 class="admin-heading">
                {{ group.key === 'saved' ? t('adminIndexers.savedCategories') : group.name }}
              </h3>
              <div
                v-for="item in group.items"
                :key="item.key"
                class="category-row"
                :class="{ selected: item.selected }"
              >
                <div class="category-name">
                  <q-checkbox v-model="item.selected" :disable="saving" :label="item.label" />
                  <span v-if="item.id != null" class="category-id">{{ item.id }}</span>
                </div>
                <div v-if="item.selected" class="category-fields">
                  <q-select
                    outlined
                    dense
                    v-model="item.model.category_type"
                    :options="categoryTypes"
                    :disable="saving"
                    :label="t('editIndexer.mediaType')"
                    emit-value
                    map-options
                  />
                  <q-select
                    outlined
                    dense
                    v-model="item.model.language"
                    :options="languageOptions"
                    :disable="saving"
                    :label="t('editIndexer.languages')"
                    clearable
                    multiple
                    use-chips
                    emit-value
                    map-options
                  />
                  <q-select
                    outlined
                    dense
                    v-model="item.model.resolution"
                    :options="resolutionOptions"
                    :disable="saving"
                    :label="t('editIndexer.resolutions')"
                    clearable
                    multiple
                    use-chips
                    emit-value
                    map-options
                  />
                </div>
              </div>
            </section>
          </q-card-section>
          <q-card-actions class="form-actions">
            <q-btn
              color="primary"
              unelevated
              no-caps
              icon="mdi-check"
              :loading="saving"
              :label="t(isEditMode ? 'editIndexer.saveIndexer' : 'createIndexer.createIndexer')"
              @click="saveIndexer"
            />
            <q-btn flat no-caps :label="t(tKey + '.back')" :disable="saving" @click="step = 1" />
            <q-btn
              flat
              no-caps
              color="grey-4"
              :disable="saving"
              :label="t('common.cancel')"
              @click="leave"
            />
            <span class="selection-count">{{
              t('adminIndexers.selected', { count: selectedCategories.length })
            }}</span>
          </q-card-actions>
        </template>
      </template>
    </q-card>
  </component>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import {
  fetchIndexerCaps,
  getIndexer,
  createIndexer,
  updateIndexer,
} from 'src/features/admin/acquisition/acquisitionAdminService'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { QPage, useQuasar } from 'quasar'
import { logger } from 'src/shared/utils/logger'
import {
  indexerMediaTypes,
  indexerCategoryGroups,
} from 'src/features/admin/acquisition/indexers/indexerCategories'
import { settingsDateFormatter } from 'src/shared/composables/useMediaFormatters'

const props = defineProps({ embedded: Boolean, indexerId: String })
const emit = defineEmits(['close'])
const router = useRouter()
const route = useRoute()
const { t, locale } = useI18n()
const formatTime = settingsDateFormatter({ locale, t })
const $q = useQuasar()
const guid = computed(() => (props.embedded ? props.indexerId : route.params.guid))
const isEditMode = computed(() => !!guid.value)
const leave = () => (props.embedded ? emit('close') : router.push('/admin/indexers'))
const tKey = computed(() => (isEditMode.value ? 'editIndexer' : 'createIndexer'))
const switches = [
  { key: 'ssl', label: 'useSSL' },
  { key: 'verify_ssl', label: 'verifySSL' },
  { key: 'enabled', label: 'enabled' },
  { key: 'rss_enabled', label: 'rssEnabled' },
]
const step = ref(1)
const steps = ref(null)
watch(
  step,
  () => {
    steps.value?.focus({ preventScroll: true })
    steps.value?.scrollIntoView?.({ block: 'start' })
  },
  { flush: 'post' },
)
const loading = ref(isEditMode.value)
const saving = ref(false)
const testingConnection = ref(false)
const showApiKey = ref(false)
const connectionResult = ref(null)
const groups = ref([])
const selectedCategories = computed(() =>
  groups.value.flatMap((group) =>
    group.items.filter((item) => item.selected).map((item) => item.model),
  ),
)
const availableCount = computed(() =>
  groups.value.reduce((n, group) => (group.key === 'saved' ? n : n + group.items.length), 0),
)
const stepOneForm = ref(null)
// Edit-mode signal from backend: there is already an api_key on file,
// form starts empty and only replaces it when admin types something.
const apiKeyConfigured = ref(false)

const indexerForm = ref({
  label: '',
  host: '',
  api_key: '',
  type: 'newznab',
  ssl: false,
  verify_ssl: true,
  enabled: true,
  rss_enabled: false,
  priority: 25,
})
const lastRssSyncAt = ref(null)
const supportsRss = ref(true)

const indexerTypes = computed(() => [
  { label: t('editIndexer.newznab'), value: 'newznab' },
  { label: t('editIndexer.torznab'), value: 'torznab' },
])
const categoryTypes = computed(() =>
  Object.entries(indexerMediaTypes).map(([value, label]) => ({ value, label: t(label) })),
)

const languageOptions = computed(() => [
  { label: t(`${tKey.value}.german`), value: 'de' },
  { label: t(`${tKey.value}.english`), value: 'en' },
  { label: t(`${tKey.value}.french`), value: 'fr' },
  { label: t(`${tKey.value}.spanish`), value: 'es' },
  { label: t(`${tKey.value}.italian`), value: 'it' },
  { label: t(`${tKey.value}.portuguese`), value: 'pt' },
  { label: t(`${tKey.value}.russian`), value: 'ru' },
  { label: t(`${tKey.value}.japanese`), value: 'ja' },
  { label: t(`${tKey.value}.korean`), value: 'ko' },
  { label: t(`${tKey.value}.chinese`), value: 'zh' },
])

const resolutionOptions = [
  { label: 'SD (480p)', value: '480p' },
  { label: 'HD (720p)', value: '720p' },
  { label: 'Full HD (1080p)', value: '1080p' },
  { label: '4K (2160p)', value: '2160p' },
]

const apiKeyHint = computed(() => {
  if (!isEditMode.value) return undefined
  return apiKeyConfigured.value ? t('editIndexer.apiKeyKeepHint') : t('editIndexer.apiKeyRequired')
})

const apiKeyRules = computed(() =>
  isEditMode.value
    ? [
        (val) =>
          apiKeyConfigured.value || (val && val.length > 0) || t('editIndexer.apiKeyRequired'),
      ]
    : [(val) => (val && val.length > 0) || t('createIndexer.apiKey')],
)

const busy = computed(() => saving.value || testingConnection.value)
watch(
  () => [
    indexerForm.value.host,
    indexerForm.value.api_key,
    indexerForm.value.type,
    indexerForm.value.ssl,
    indexerForm.value.verify_ssl,
  ],
  () => {
    if (connectionResult.value?.connected)
      groups.value = indexerCategoryGroups([], selectedCategories.value)
    connectionResult.value = null
  },
)
async function skipTest() {
  if (!busy.value && (await stepOneForm.value.validate())) step.value = 2
}
async function testConnection() {
  if (busy.value) return
  if (connectionResult.value?.connected) {
    step.value = 2
    return
  }
  testingConnection.value = true
  try {
    const { host, api_key, ssl, verify_ssl, type } = indexerForm.value
    const data = await fetchIndexerCaps({ host, api_key, ssl, verify_ssl, plugin_type: type })
    connectionResult.value = data
    if (data.connected) {
      groups.value = indexerCategoryGroups(data.categories || [], selectedCategories.value)
      step.value = 2
    }
  } catch {
    connectionResult.value = { connected: false }
  } finally {
    testingConnection.value = false
  }
}
const loadIndexer = async () => {
  try {
    const indexerGuid = guid.value
    const indexer = await getIndexer(indexerGuid)

    // api_key is never returned from the server; only the "configured" flag.
    apiKeyConfigured.value = !!indexer.api_key_configured
    indexerForm.value = {
      label: indexer.label || '',
      host: indexer.host || '',
      api_key: '',
      type: indexer.type || 'newznab',
      ssl: indexer.ssl || false,
      verify_ssl: indexer.verify_ssl !== false,
      enabled: indexer.enabled !== false,
      rss_enabled: !!indexer.rss_enabled,
      priority: indexer.priority ?? 25,
    }
    lastRssSyncAt.value = indexer.last_rss_sync_at || null
    supportsRss.value = indexer.supports_rss !== false

    groups.value = indexerCategoryGroups([], indexer.categories || [])
  } catch (e) {
    // Indexer not found or fetch failed; navigate back to list
    logger.error('Failed to load indexer', e.response?.status)
    $q.notify({ type: 'negative', message: t('editIndexer.loadError') })
    leave()
  } finally {
    loading.value = false
  }
}

const buildCategoriesPayload = (categories) =>
  categories.map((c) => ({
    label: c.label,
    category_type: c.category_type,
    newznab_category_id: c.newznab_category_id,
    language: c.language || null,
    resolution: c.resolution || null,
    platform: c.platform || null,
  }))

const saveIndexer = async () => {
  if (busy.value) return
  try {
    saving.value = true

    const payload = {
      label: indexerForm.value.label,
      host: indexerForm.value.host,
      type: indexerForm.value.type,
      ssl: indexerForm.value.ssl,
      verify_ssl: indexerForm.value.verify_ssl,
      enabled: indexerForm.value.enabled,
      rss_enabled: indexerForm.value.rss_enabled,
      priority: indexerForm.value.priority,
      categories: buildCategoriesPayload(selectedCategories.value),
    }

    if (isEditMode.value) {
      // Only send api_key when admin actually typed something; backend
      // treats empty/omitted as "keep the existing secret".
      if (indexerForm.value.api_key && indexerForm.value.api_key.length > 0) {
        payload.api_key = indexerForm.value.api_key
      }
      await updateIndexer(guid.value, payload)
    } else {
      payload.api_key = indexerForm.value.api_key
      await createIndexer(payload)
    }

    leave()
  } catch (err) {
    logger.error('Failed to save indexer', err.response?.status)
    $q.notify({ type: 'negative', message: t(tKey.value + '.saveError') })
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  if (isEditMode.value) loadIndexer()
})
</script>
<style scoped lang="scss">
.indexer-panel {
  margin-inline: auto;
  max-width: 860px;
  --pad: clamp(14px, 3vw, 24px);
  --line: #ffffff16;
  --surface: var(--admin-panel, #101010);
  container: editor / inline-size;
  background: var(--surface);
}
.steps {
  scroll-margin-top: calc(68px + env(safe-area-inset-top, 0px));
  outline: none;
  list-style: none;
  display: flex;
  align-items: center;
  gap: 20px;
  margin: 0;
  border-bottom: 1px solid var(--line);
  padding: 16px var(--pad);
  font-size: 14px;
  color: #a7acb6;
  li {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  span {
    display: grid;
    place-items: center;
    min-width: 22px;
    height: 22px;
    border-radius: 50%;
    background: #ffffff12;
    font-size: 12px;
  }
  [aria-current] {
    color: #fff;
    font-weight: 600;
    span {
      background: #7abaff;
      color: #101419;
    }
  }
}
.connection-fields,
.category-picker {
  padding: var(--pad);
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 18px;
}
.indexer-panel :deep(.q-field__control) {
  border-radius: 9px;
}
.indexer-panel :deep(.q-field) {
  min-width: 0;
}
.indexer-panel :deep(.q-field__bottom) {
  padding: 6px 0 0;
}
.switches {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(226px, 100%), 1fr));
  padding: 6px 8px;
  gap: 2px 6px;
  background: #ffffff06;
  border-radius: 12px;
}
.priority {
  max-width: 180px;
}
.category-picker h3 {
  margin: 0 0 8px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.category-row {
  background: #ffffff06;
  border-radius: 12px;
  border: 1px solid var(--line);
  padding: 6px 12px;
  & + .category-row {
    margin-top: 7px;
  }
  &.selected {
    border-color: #67b0ff55;
  }
}
.category-name {
  display: flex;
  gap: 10px;
  align-items: center;
  overflow-wrap: anywhere;
  .q-checkbox {
    margin-left: -8px;
  }
  .category-id {
    margin-left: auto;
    font-size: 12px;
    color: #a7acb6;
    font-variant-numeric: tabular-nums;
  }
}
.category-fields {
  display: grid;
  gap: 14px;
  grid-template-columns: repeat(auto-fit, minmax(min(194px, 100%), 1fr));
  padding: 10px 0 8px;
}
.form-actions {
  display: flex;
  gap: 8px;
  background: var(--surface);
  padding: 14px var(--pad) calc(14px + env(safe-area-inset-bottom, 0px));
  border-top: 1px solid var(--line);
  .q-btn {
    margin: 0;
    border-radius: 9px;
    min-height: 40px;
  }
}
@media (min-height: 540px) {
  .category-row :deep([tabindex]) {
    scroll-margin-bottom: calc(132px + env(safe-area-inset-bottom, 0px));
  }
  .category-picker + .form-actions {
    position: sticky;
    bottom: 0;
    z-index: 1;
    border-radius: 0 0 15px 15px;
  }
}
.selection-count {
  margin-left: auto;
  font-size: 13px;
  color: #bbc4ce;
}
@container editor (max-width:460px) {
  .steps {
    gap: 12px;
    font-size: 13px;
    li {
      gap: 5px;
    }
  }
  .form-actions .q-btn:first-child {
    width: 100%;
  }
  .form-actions .q-btn:not(:first-child) {
    flex-grow: 1;
  }
  .selection-count {
    margin: 0 auto;
  }
}
@container editor (max-width:295px) {
  .steps {
    font-size: 12px;
    gap: 9px;
  }
  .steps span {
    display: none;
  }
}
</style>
