<template>
  <div class="backup-layout">
    <section>
      <h3>{{ t('adminSettings.backups.exportTitle') }}</h3>
      <div class="fields">
        <q-btn
          v-for="[kind, label, icon] in [
            ['settings', 'exportSettings', 'mdi-cog-transfer'],
            ['database', 'exportDatabase', 'mdi-database-export'],
          ]"
          :key="kind"
          outline
          no-caps
          :icon="icon"
          :label="t('adminSettings.backups.' + label)"
          :loading="backupLoading === kind"
          :disable="!!backupLoading"
          @click="exportBackup(kind)"
        />
      </div>
      <p role="alert" v-if="exportError" class="text-warning q-mt-md">
        {{ t('adminSettings.backups.exportFailed') }}
      </p>
      <q-input
        v-if="backupPayloadText"
        :model-value="backupPayloadText"
        type="textarea"
        rows="6"
        readonly
        outlined
        :label="t('adminSettings.backups.exportOutput')"
        class="q-mt-md"
        spellcheck="false"
      />
    </section>
    <section class="feature-section">
      <h3>{{ t('adminSettings.backups.restoreTitle') }}</h3>
      <q-input
        outlined
        v-model="restorePayloadText"
        type="textarea"
        rows="4"
        spellcheck="false"
        :label="t('adminSettings.backups.restorePayload')"
        :disable="!!restoreLoading"
        class="q-mt-md q-mb-sm"
      />
      <div class="switch-list">
        <q-toggle
          left-label
          dense
          v-model="restoreDryRun"
          :label="t('adminSettings.backups.dryRun')"
          :disable="!!restoreLoading"
        />
        <q-toggle
          left-label
          dense
          v-model="restoreSkipRedacted"
          :label="t('adminSettings.backups.skipRedacted')"
          :disable="!!restoreLoading"
        />
        <q-toggle
          left-label
          dense
          color="negative"
          v-model="restoreDeleteMissingRows"
          :label="t('adminSettings.backups.deleteMissingRows')"
          :disable="!!restoreLoading"
        />
      </div>
      <q-input
        v-if="restoreDeleteMissingRows"
        v-model="restoreDeleteMissingTablesText"
        :label="t('adminSettings.backups.deleteMissingTables')"
        :hint="t('adminSettings.backups.deleteMissingTablesHint')"
        outlined
        dense
        class="q-mt-sm"
        :disable="!!restoreLoading"
      />
      <q-input
        v-if="restoreRequiresConfirmation"
        v-model="restoreConfirmation"
        :label="$t('adminSettings.backups.destructiveConfirmation')"
        :hint="$t('adminSettings.backups.destructiveConfirmationHint')"
        outlined
        dense
        color="negative"
        class="q-mt-md"
      />
      <q-banner v-if="restoreDryRun" rounded class="bg-grey-10 text-grey-4 q-mt-md">
        <template v-slot:avatar>
          <q-icon name="mdi-shield-check" color="info" />
        </template>
        {{ $t('adminSettings.backups.dryRunInfo') }}
      </q-banner>
      <q-banner v-else-if="restoreDeleteMissingRows" rounded class="bg-negative text-white q-mt-md">
        <template v-slot:avatar>
          <q-icon name="mdi-alert" color="white" />
        </template>
        {{ $t('adminSettings.backups.destructiveInfo') }}
      </q-banner>
      <div class="form-actions q-mt-md">
        <q-btn
          color="primary"
          icon="mdi-database-import"
          :label="
            $t(
              restoreDryRun
                ? 'adminSettings.backups.checkDatabase'
                : 'adminSettings.backups.restoreDatabase',
            )
          "
          :loading="restoreLoading === 'database'"
          :disable="restoreDatabaseDisabled"
          no-caps
          @click="restoreDatabaseBackup"
        />
        <q-btn
          flat
          color="primary"
          icon="mdi-cog-transfer"
          :label="$t('adminSettings.backups.restoreSettings')"
          :loading="restoreLoading === 'settings'"
          :disable="restoreSettingsDisabled"
          no-caps
          @click="restoreSettingsBackup"
        />
      </div>
      <q-banner v-if="restoreError" rounded class="bg-negative text-white q-mt-md">
        {{ restoreError }}
      </q-banner>
      <q-list v-if="restoreResult" dense bordered class="q-mt-md">
        <q-item>
          <q-item-section>
            <q-item-label>{{ $t('adminSettings.backups.restoreResult') }}</q-item-label>
            <q-item-label caption>
              {{ restoreResultSummary }}
            </q-item-label>
          </q-item-section>
        </q-item>
        <q-item v-if="restoreResult.errors?.length">
          <q-item-section>
            <q-item-label>{{ $t('adminSettings.backups.restoreErrors') }}</q-item-label>
            <q-item-label v-for="error in restoreResult.errors" :key="error" caption>
              {{ error }}
            </q-item-label>
          </q-item-section>
        </q-item>
      </q-list>
    </section>
  </div>
</template>
<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  getSettingsBackup,
  getDatabaseBackup,
  restoreDatabaseBackup as restoreDatabaseBackupApi,
  restoreSettingsBackup as restoreSettingsBackupApi,
} from 'src/features/admin/system/systemAdminService'

const props = defineProps({
  reloadSettings: {
    type: Function,
    default: () => Promise.resolve(),
  },
})

const { t } = useI18n()

const backupLoading = ref(null)
const backupPayloadText = ref('')
const restorePayloadText = ref('')
const restoreDryRun = ref(true)
const restoreSkipRedacted = ref(true)
const restoreDeleteMissingRows = ref(false)
const restoreDeleteMissingTablesText = ref('')
const restoreConfirmation = ref('')
const restoreLoading = ref(null)
const restoreResult = ref(null)
const restoreError = ref('')

const restoreRequiresConfirmation = computed(
  () => restoreDeleteMissingRows.value && !restoreDryRun.value,
)

const restoreDatabaseDisabled = computed(
  () =>
    restoreLoading.value !== null ||
    !restorePayloadText.value.trim() ||
    (restoreRequiresConfirmation.value && restoreConfirmation.value !== 'DELETE_MISSING_ROWS'),
)

const restoreSettingsDisabled = computed(
  () => restoreLoading.value !== null || !restorePayloadText.value.trim(),
)

const restoreResultSummary = computed(() => {
  if (!restoreResult.value) return ''
  if ('restored_rows' in restoreResult.value) {
    return t('adminSettings.backups.databaseRestoreSummary', restoreResult.value)
  }
  return t('adminSettings.backups.settingsRestoreSummary', restoreResult.value)
})

const formatBackupPayload = (payload) => JSON.stringify(payload, null, 2)

const parseRestorePayload = () => {
  const payload = JSON.parse(restorePayloadText.value)
  return payload && typeof payload === 'object' ? payload : {}
}

const restoreDeleteMissingTables = () =>
  restoreDeleteMissingTablesText.value
    .split(',')
    .map((table) => table.trim())
    .filter(Boolean)

const exportError = ref(false)
async function exportBackup(kind) {
  if (backupLoading.value) return
  backupLoading.value = kind
  exportError.value = false
  backupPayloadText.value = ''
  try {
    const data = await (kind === 'settings' ? getSettingsBackup() : getDatabaseBackup())
    backupPayloadText.value = formatBackupPayload(data)
  } catch {
    exportError.value = true
  } finally {
    backupLoading.value = null
  }
}

const restoreDatabaseBackup = async () => {
  restoreLoading.value = 'database'
  restoreResult.value = null
  restoreError.value = ''
  try {
    const payload = parseRestorePayload()
    const data = await restoreDatabaseBackupApi({
      tables: payload.tables || payload,
      dry_run: restoreDryRun.value,
      skip_redacted: restoreSkipRedacted.value,
      delete_missing_rows: restoreDeleteMissingRows.value,
      delete_missing_tables: restoreDeleteMissingRows.value ? restoreDeleteMissingTables() : [],
      destructive_confirmation: restoreConfirmation.value || null,
    })
    restoreResult.value = data
    if (!restoreDryRun.value) await props.reloadSettings()
  } catch (error) {
    restoreError.value = error.response?.data?.detail || error.message
  } finally {
    restoreLoading.value = null
  }
}

const restoreSettingsBackup = async () => {
  restoreLoading.value = 'settings'
  restoreResult.value = null
  restoreError.value = ''
  try {
    const payload = parseRestorePayload()
    const data = await restoreSettingsBackupApi({
      settings: payload.settings || payload,
      skip_redacted: restoreSkipRedacted.value,
    })
    restoreResult.value = data
    await props.reloadSettings()
  } catch (error) {
    restoreError.value = error.response?.data?.detail || error.message
  } finally {
    restoreLoading.value = null
  }
}
</script>
