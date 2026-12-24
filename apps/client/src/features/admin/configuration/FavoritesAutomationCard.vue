<template>
  <q-linear-progress v-if="loading" indeterminate />
  <q-banner v-else-if="error" rounded class="bg-grey-10 text-warning" role="alert">
    {{ t('adminSettings.errors.loadFailed') }}
  </q-banner>
  <div v-else-if="values" class="settings-form">
    <div class="switch-list">
      <q-toggle
        v-for="[key, label] in flags"
        :key="key"
        left-label
        dense
        :model-value="values[key]"
        :label="t('adminSettings.automation.' + label)"
        :disable="busy.has(key)"
        @update:model-value="update(key, $event)"
      />
    </div>
    <div class="fields">
      <q-input
        v-for="[key, label, maximum] in numbers"
        :key="key"
        outlined
        dense
        :model-value="draft[key] ?? values[key]"
        type="number"
        min="1"
        :max="maximum"
        step="1"
        :label="t('adminSettings.automation.' + label)"
        hide-bottom-space
        :disable="busy.has(key)"
        :rules="[
          (value) =>
            valid(value, maximum) ||
            t(
              maximum
                ? 'adminSettings.automation.invalidInterval'
                : 'adminSettings.automation.invalidNumeric',
            ),
        ]"
        @update:model-value="draft[key] = $event ?? ''"
        @blur="commit(key, maximum)"
        @keydown.enter.prevent="$event.target.blur()"
      />
    </div>
    <p class="form-note">{{ t('adminSettings.automation.info') }}</p>
  </div>
</template>
<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { reactive } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import {
  getAutomationSettings,
  saveAutomationSettings,
} from 'src/features/admin/system/systemAdminService'

const { t } = useI18n()
const $q = useQuasar()
const {
  data: values,
  loading,
  error,
  refresh,
} = useAsyncResource(getAutomationSettings, { immediate: true })
const busy = reactive(new Set())
const draft = reactive({})
const flags = [
  ['favorites_autodownload_enabled', 'autodownload'],
  ['upgrades_enabled', 'upgrades'],
  ['rss_sync_enabled', 'rssSync'],
  ['realtime_library_monitor', 'realtimeLibraryMonitor'],
]
const numbers = [
  ['library_scan_interval_hours', 'libraryScanInterval', 168],
  ['rss_min_interval_minutes', 'rssInterval'],
  ['upgrade_scan_batch_size', 'batchSize'],
  ['max_concurrent_upgrade_downloads', 'maxConcurrent'],
]
function valid(value, max) {
  const n = Number(value)
  return Number.isSafeInteger(n) && n >= 1 && (max === undefined || n <= max)
}
function commit(key, max) {
  if (!(key in draft)) return
  if (!valid(draft[key], max)) return
  update(key, Number(draft[key]))
}
async function update(key, value) {
  if (busy.has(key)) return
  if (value === values.value[key]) {
    delete draft[key]
    return
  }
  busy.add(key)
  const initial = values.value
  try {
    // Responses contain the full form. Only the changed field belongs to this request.
    const data = await saveAutomationSettings({ [key]: value })
    if (values.value === initial) initial[key] = data[key]
  } catch {
    $q.notify({ type: 'negative', message: t('adminSettings.errors.saveFailed') })
  } finally {
    busy.delete(key)
    delete draft[key]
  }
}
function reload() {
  for (const key of Object.keys(draft)) delete draft[key]
  return refresh()
}
defineExpose({ reload })
usePageRefresh(refresh, 15000, { enabled: () => Boolean(error.value) && !loading.value })
</script>
