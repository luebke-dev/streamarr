<template>
  <q-banner v-if="failed && visible" rounded class="bg-grey-10 text-warning" role="alert">
    {{ t('adminRuntimes.loadFailed') }}
    <template #action>
      <q-btn flat no-caps :label="t('common.retry')" @click="load" />
    </template>
  </q-banner>
  <q-skeleton v-if="visible && loading && !ready" height="180px" />
  <GameRunnerList
    v-if="ready && section === 'runners'"
    :runners="runners"
    :platforms="platforms"
    :busy="loading || saving || failed"
    @enable="setEnabled"
    :in-use="inUse"
    @create="openCreate"
    @edit="openEdit"
    @clone="clone"
    @delete="confirmDelete"
  />
  <SettingsForm
    v-if="ready && loadOfferings"
    v-show="section === 'offerings'"
    track-changes
    :label="t('common.save')"
    :load="loadOfferings"
    :save="saveSelection"
    @dirty="$emit('dirty', $event)"
    @saving="$emit('saving', $event)"
    v-slot="{ values, saving: busy }"
  >
    <GameOfferings
      :model-value="values"
      :platforms="platforms"
      :stores="stores"
      :busy="busy || loading || failed"
      @edit="openEdit"
    />
  </SettingsForm>

  <!-- Create / Edit Dialog -->
  <q-dialog v-model="showFormDialog" persistent>
    <q-card dark style="width: 760px; max-width: 96vw">
      <q-card-section>
        <div class="text-h6">
          {{
            binding
              ? launcherName(form.launcher)
              : t(editing ? 'adminRuntimes.editRuntime' : 'adminRuntimes.createRuntime')
          }}
        </div>
      </q-card-section>

      <q-form @submit.prevent="save">
        <q-card-section class="profile-fields">
          <template v-if="binding">
            <q-select
              v-model="form.runner_guid"
              emit-value
              map-options
              dense
              outlined
              :options="compatible"
              :label="t('adminRuntimes.executor')"
            />
            <div class="text-caption text-grey-5">{{ t('adminRuntimes.inherit') }}</div>
          </template>
          <template v-else>
            <q-banner v-if="form.kind === 'emulator'" dense rounded class="bg-grey-10 text-grey-4">
              <strong>{{ form.manifest.title }}</strong>
              <div v-if="form.manifest.id === 'switch2'">{{ t('adminRuntimes.homebrewOnly') }}</div>
              <div v-else-if="form.manifest.id === 'ps5'">{{ t('adminRuntimes.ps5Formats') }}</div>
              <div>{{ t('adminRuntimes.emulatorHint') }}</div>
            </q-banner>
            <q-input
              v-model.trim="form.name"
              maxlength="64"
              dense
              outlined
              dark
              :label="$t('adminRuntimes.name')"
              :hint="$t('adminRuntimes.nameHint')"
              :disable="editing && form.is_builtin"
              :rules="[(v) => !!v || $t('adminRuntimes.required')]"
            />
            <q-input
              v-model.trim="form.kind"
              :readonly="form.is_builtin"
              maxlength="32"
              dense
              outlined
              dark
              :label="$t('adminRuntimes.kind')"
              :hint="$t('adminRuntimes.kindHint')"
              :rules="[(v) => !!v || $t('adminRuntimes.required')]"
            />
            <q-input
              v-model.trim="form.docker_image"
              dense
              outlined
              dark
              :label="$t('adminRuntimes.dockerImage')"
              :hint="$t('adminRuntimes.dockerImageHint')"
              :error="Boolean(imageError)"
              :error-message="imageError"
              :rules="[(v) => !!v || $t('adminRuntimes.required')]"
            />
            <div class="profile-pair">
              <q-select
                v-model="form.runtime_profile"
                :readonly="form.is_builtin"
                :options="runtimeProfileOptions"
                dense
                outlined
                dark
                emit-value
                map-options
                :label="$t('adminRuntimes.runtimeProfile')"
                :hint="$t('adminRuntimes.runtimeProfileHint')"
              />
              <q-select
                v-model="form.state_scope"
                :options="stateScopeOptions"
                :readonly="form.is_builtin"
                dense
                outlined
                dark
                emit-value
                map-options
                :label="$t('adminRuntimes.stateScope')"
                :hint="$t('adminRuntimes.stateScopeHint')"
              />
            </div>
            <q-select
              v-if="!form.is_builtin"
              v-model="form.platforms"
              :options="platforms"
              option-value="slug"
              option-label="label"
              :label="t('adminRuntimes.platforms')"
              :hint="t('adminRuntimes.platformHint')"
              emit-value
              map-options
              dense
              outlined
              multiple
              use-chips
            />
            <q-input
              v-if="!form.is_builtin && form.state_scope === 'game'"
              v-model="form.savePaths"
              type="textarea"
              autogrow
              outlined
              dense
              :label="t('adminRuntimes.folders')"
              :hint="t('adminRuntimes.folderHint')"
              placeholder="data/saves"
            />
            <div v-else-if="form.is_builtin && form.manifest.save_folders?.length">
              <strong>{{ t('adminRuntimes.folders') }}</strong>
              <code v-for="path in form.manifest.save_folders" :key="path" class="launcher-build"
                >{{ form.manifest.home }}/{{ path }}</code
              >
              <code
                v-for="(system, core) in form.manifest.private_systems"
                :key="core"
                class="launcher-build"
                >{{ core }} · {{ form.manifest.home }}/{{ system.save_folder }}</code
              >
            </div>
            <div v-else class="text-caption text-grey-5">{{ t('adminRuntimes.byTitle') }}</div>
          </template>
          <q-separator dark />
          <RunnerSettings
            v-model="settings"
            :kind="fieldKind"
            :profile="form.runtime_profile"
            :inherited="runnerFor(form)?.env"
            :manifest="runnerFor(form)?.manifest || form.manifest"
          />
          <q-separator dark />
          <!-- Env key-value editor -->
          <div>
            <div class="row items-center justify-between q-mb-xs">
              <div class="text-subtitle2">{{ $t('adminRuntimes.env') }}</div>
              <q-btn
                flat
                dense
                size="sm"
                icon="mdi-plus"
                color="primary"
                :label="$t('adminRuntimes.addVar')"
                no-caps
                @click="addEnvRow"
              />
            </div>
            <div class="text-caption text-grey-5 q-mb-sm">
              {{ $t('adminRuntimes.envHint') }}
            </div>
            <div
              v-for="(row, i) in envRows"
              v-show="!managed.has(row.key)"
              :key="i"
              class="row q-col-gutter-sm items-center q-mb-xs"
            >
              <q-input
                class="col"
                v-model.trim="row.key"
                dense
                outlined
                dark
                :placeholder="$t('adminRuntimes.envKey')"
              />
              <q-input
                class="col"
                v-model="row.value"
                dense
                outlined
                dark
                :placeholder="$t('adminRuntimes.envValue')"
              />
              <q-btn flat dense round icon="mdi-close" color="negative" @click="removeEnvRow(i)" />
            </div>
            <div v-if="envRows.length === 0" class="text-caption text-grey-6">
              {{ $t('adminRuntimes.noEnv') }}
            </div>
          </div>
        </q-card-section>

        <q-card-actions align="right" class="profile-actions q-pa-md">
          <q-btn flat :label="$t('common.cancel')" color="grey-7" v-close-popup />
          <q-btn
            type="submit"
            :label="$t('common.save')"
            color="primary"
            :loading="saving"
            :disable="Boolean(!binding && imageError)"
          />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>

  <!-- Delete Confirmation Dialog -->
  <q-dialog v-model="showDeleteDialog" persistent>
    <q-card dark>
      <q-card-section>
        <div class="text-h6">{{ $t('adminRuntimes.deleteRuntime') }}</div>
      </q-card-section>
      <q-card-section class="q-pt-none">
        {{ $t('adminRuntimes.deleteConfirm', { name: runtimeToDelete?.name }) }}
      </q-card-section>
      <q-card-actions align="right">
        <q-btn flat :label="$t('common.cancel')" color="grey-7" v-close-popup />
        <q-btn
          flat
          :label="$t('common.delete')"
          color="negative"
          :loading="deleting"
          @click="deleteRuntime"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import GameRunnerList from './GameRunnerList.vue'
import GameOfferings from '../libraries/GameOfferings.vue'
import SettingsForm from '../configuration/SettingsForm.vue'
import { useRouter } from 'vue-router'
import RunnerSettings from 'src/features/admin/game-runtimes/RunnerSettings.vue'
import {
  imageDefaults,
  bindingFields,
  runnerFields,
  validLimits,
  validImage,
} from 'src/features/admin/game-runtimes/runnerSettings'
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { logger } from 'src/shared/utils/logger'
import {
  listRuntimes,
  launcherPresets,
  createRuntime,
  updateRuntime,
  removeRuntime,
} from 'src/features/admin/game-runtimes/gameRuntimesService'

const props = defineProps({
  section: { type: String, required: true },
  platforms: { type: Array, default: () => [] },
  loadOfferings: Function,
  saveOfferings: Function,
})
defineEmits(['dirty', 'saving'])

const { t } = useI18n()
const $q = useQuasar()

const router = useRouter()
const visible = computed(() => ['runners', 'offerings'].includes(props.section))
const ready = ref(false)
const loading = ref(true)
const failed = ref(false)
const saving = ref(false)
const deleting = ref(false)
const runtimes = ref([])
const presets = ref([])

const showFormDialog = ref(false)
const editing = ref(false)
const editGuid = ref(null)
const form = ref(emptyForm())
const envRows = ref([])

const showDeleteDialog = ref(false)
const runtimeToDelete = ref(null)

const runtimeProfileOptions = [
  { label: 'gow-app', value: 'gow-app' },
  { label: 'none (raw container)', value: 'none' },
]
const stateScopeOptions = computed(() => [
  { label: t('adminRuntimes.scope.game'), value: 'game' },
  { label: t('adminRuntimes.scope.user'), value: 'user' },
])

const runners = computed(() => runtimes.value.filter((row) => !row.launcher))
const bindings = computed(() => runtimes.value.filter((row) => row.launcher))
const stores = computed(() =>
  presets.value.map((preset) => {
    const row = bindings.value.find((binding) => binding.launcher === preset.launcher)
    const runner = row
      ? runnerFor(row)
      : runners.value.find((r) => r.is_builtin && r.kind === preset.runner)
    const fallback = preset.runner === 'linux' ? 'Linux' : 'Wine'
    return {
      ...preset,
      row,
      disabled: runner?.enabled === false,
      runnerName: runner && !runner.is_builtin ? runner.name : fallback,
    }
  }),
)
const binding = computed(() => !!form.value.runner_guid)
const runnerFor = (row) => runners.value.find((r) => r.guid === row.runner_guid)
const inUse = (row) => bindings.value.some((b) => b.runner_guid === row.guid)
const compatible = computed(() => {
  const store = presets.value.find((p) => p.launcher === form.value.launcher)
  return runners.value
    .filter((r) => r.kind === store?.runner && r.runtime_profile === 'gow-app')
    .map((r) => ({ value: r.guid, label: r.name }))
})
const fieldKind = computed(() =>
  binding.value ? bindingFields(form.value.launcher, runnerFor(form.value)?.kind) : form.value.kind,
)
const imageError = computed(() => validateDockerImage(form.value.docker_image))

function emptyForm() {
  return {
    launcher: null,
    runner_guid: null,
    name: '',
    kind: '',
    docker_image: '',
    runtime_profile: 'gow-app',
    state_scope: 'game',
    is_builtin: false,
    manifest: {},
    platforms: [],
    savePaths: '',
  }
}

async function setEnabled(row, enabled) {
  if (loading.value || saving.value || failed.value) return
  saving.value = true
  try {
    await updateRuntime(row.guid, { enabled })
    await load()
  } catch {
    $q.notify({ type: 'negative', message: t('adminRuntimes.saveFailed') })
  } finally {
    saving.value = false
  }
}

function launcherName(key) {
  return presets.value.find((row) => row.launcher === key)?.title || key
}

function validateDockerImage(value) {
  return validImage(value) ? '' : t('adminRuntimes.invalidDockerImage')
}

function addEnvRow() {
  envRows.value.push({ key: '', value: '' })
}
function removeEnvRow(i) {
  envRows.value.splice(i, 1)
}

function loadEnvRows(env) {
  const obj = env && typeof env === 'object' ? env : {}
  return Object.entries(obj).map(([key, value]) => ({ key, value: String(value ?? '') }))
}

function collectEnv() {
  const out = {}
  for (const row of envRows.value) {
    const key = String(row.key || '').trim()
    if (key) out[key] = String(row.value ?? '')
  }
  return out
}

const managed = computed(() =>
  runnerFields(fieldKind.value, form.value.runtime_profile, collectEnv()),
)
const settings = computed({
  get: collectEnv,
  set(next) {
    // Keep unsaved rows in the advanced editor when editing a typed option.
    envRows.value = envRows.value.filter((row) => !managed.value.has(row.key))
    for (const [key, value] of Object.entries(next)) {
      if (!envRows.value.some((row) => row.key === key)) envRows.value.push({ key, value })
    }
  },
})

function clone(row) {
  openEdit(row)
  editing.value = false
  editGuid.value = null
  form.value.name = ''
  form.value.launcher = null
  form.value.is_builtin = false
}

async function saveSelection(values, saved) {
  const result = await props.saveOfferings(values, saved)
  // Enabling a store for the first time creates its runner binding on the server.
  if (result.allowed_launchers.some((key) => !saved.allowed_launchers.includes(key))) {
    await load()
  }
  return result
}

const load = async () => {
  loading.value = true
  failed.value = false
  try {
    const [rows, options] = await Promise.all([
      listRuntimes(),
      ready.value ? presets.value : launcherPresets(),
    ])
    runtimes.value = rows
    presets.value = options
    ready.value = true
    // Consume this once, even when reloading or revisiting the history entry.
    const { history } = router.options
    const image = history.state?.profileImage
    if (props.section === 'runners' && typeof image === 'string') {
      history.replace(history.location, { profileImage: null })
      if (image && !validateDockerImage(image)) createFromImage(image)
    }
  } catch (error) {
    logger.error('Error loading game runtimes:', error)
    failed.value = true
  } finally {
    loading.value = false
  }
}

function createFromImage(image) {
  openCreate()
  Object.assign(form.value, imageDefaults(image, runtimes.value), { docker_image: image })
}

function openCreate() {
  editing.value = false
  editGuid.value = null
  form.value = emptyForm()
  envRows.value = []
  showFormDialog.value = true
}

function openEdit(row) {
  editing.value = true
  editGuid.value = row.guid
  form.value = {
    launcher: row.launcher ?? null,
    runner_guid: row.runner_guid ?? null,
    name: row.name,
    kind: row.kind,
    docker_image: row.docker_image,
    runtime_profile: row.runtime_profile,
    state_scope: row.state_scope,
    is_builtin: row.is_builtin,
    manifest: row.manifest || {},
    platforms: [...(row.manifest?.platforms || [])],
    savePaths: (row.manifest?.save_folders || []).join('\n'),
  }
  envRows.value = loadEnvRows(row.env)
  showFormDialog.value = true
}

async function save() {
  if (!binding.value && validateDockerImage(form.value.docker_image)) return
  if (!validLimits(settings.value))
    return $q.notify({ type: 'negative', message: t('runner.invalid') })
  saving.value = true
  try {
    const payload = binding.value
      ? { runner_guid: form.value.runner_guid, env: collectEnv() }
      : {
          kind: form.value.kind,
          docker_image: form.value.docker_image,
          runtime_profile: form.value.runtime_profile,
          state_scope: form.value.state_scope,
          env: collectEnv(),
        }
    if (!binding.value && !form.value.is_builtin) {
      payload.platforms = form.value.platforms
      payload.save_folders =
        form.value.state_scope === 'game'
          ? form.value.savePaths
              .split(/\r?\n/)
              .map((line) => line.trim())
              .filter(Boolean)
          : []
    }
    if (editing.value) {
      // Don't send `name` for builtins (backend rejects renaming them).
      if (!form.value.is_builtin && !binding.value) payload.name = form.value.name
      await updateRuntime(editGuid.value, payload)
    } else {
      payload.name = form.value.name
      await createRuntime(payload)
    }
    showFormDialog.value = false
    $q.notify({ type: 'positive', position: 'top', message: t('adminRuntimes.saved') })
    await load()
  } catch (error) {
    logger.error('Error saving runtime:', error)
    const detail = error?.response?.data?.detail
    $q.notify({ type: 'negative', message: detail || t('adminRuntimes.saveFailed') })
  } finally {
    saving.value = false
  }
}

function confirmDelete(row) {
  runtimeToDelete.value = row
  showDeleteDialog.value = true
}

async function deleteRuntime() {
  if (!runtimeToDelete.value) return
  deleting.value = true
  try {
    await removeRuntime(runtimeToDelete.value.guid)
    showDeleteDialog.value = false
    runtimeToDelete.value = null
    $q.notify({ type: 'positive', message: t('adminRuntimes.deleted') })
    await load()
  } catch (error) {
    logger.error('Error deleting runtime:', error)
    const detail = error?.response?.data?.detail
    $q.notify({ type: 'negative', message: detail || t('adminRuntimes.deleteFailed') })
  } finally {
    deleting.value = false
  }
}

onMounted(load)
usePageRefresh(load, 15000, {
  enabled: () => failed.value && !loading.value && !showFormDialog.value && !showDeleteDialog.value,
})
</script>

<style scoped>
.profile-actions {
  position: sticky;
  bottom: 0;
  z-index: 2;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
  background: #101113;
}
.profile-fields :deep(.q-field) {
  scroll-margin-bottom: 84px;
}
.profile-fields,
.profile-pair {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
.profile-fields :deep(.q-field--with-bottom) {
  padding-bottom: 0;
}
.profile-fields :deep(.q-field__bottom) {
  position: static;
  padding: 6px 2px 0;
  overflow-wrap: anywhere;
}
@media (min-width: 600px) {
  .profile-pair {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.launcher-build {
  display: block;
  overflow-wrap: anywhere;
  display: block;
  margin-top: 6px;
  padding: 8px;
  background: #080808;
  border-radius: 6px;
  font-size: 0.8rem;
  line-height: 1.5;
  letter-spacing: normal;
  overflow-wrap: anywhere;
  user-select: all;
}
</style>
