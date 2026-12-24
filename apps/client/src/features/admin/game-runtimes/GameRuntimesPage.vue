<template>
  <q-page class="admin-config">
    <FloatingAddButton :label="t('adminRuntimes.createRuntime')" @click="openCreate" />

    <q-banner v-if="failed" rounded class="bg-grey-10 text-warning" role="alert">
      {{ t('adminRuntimes.loadFailed') }}
    </q-banner>
    <div v-else-if="loading" class="flex flex-center" style="min-height: 400px">
      <q-spinner color="primary" size="3em" />
    </div>

    <!-- Runtimes List -->
    <q-table
      v-else
      class="admin-card profiles"
      :rows="runtimes"
      :columns="columns"
      row-key="guid"
      :pagination="{ rowsPerPage: 0 }"
      hide-pagination
      flat
      bordered
      dark
    >
      <template v-slot:body-cell-name="props">
        <q-td :props="props">
          <div class="row items-center q-gutter-xs">
            <span class="text-weight-medium">{{ props.row.name }}</span>
            <q-chip
              v-if="props.row.launcher"
              dense
              size="sm"
              color="primary"
              text-color="white"
              icon="mdi-rocket-launch-outline"
              :label="launcherName(props.row.launcher)"
            />
            <q-chip
              v-if="props.row.is_builtin"
              dense
              size="sm"
              color="blue-grey-7"
              text-color="white"
              :label="$t('adminRuntimes.builtin')"
            />
          </div>
        </q-td>
      </template>

      <template v-slot:body-cell-docker_image="props">
        <q-td :props="props" class="profile-image">
          <code class="runtime-image">{{ props.row.docker_image }}</code>
        </q-td>
      </template>

      <template v-slot:body-cell-runtime_profile="props">
        <q-td :props="props">
          <q-chip
            dense
            size="sm"
            color="deep-purple-6"
            text-color="white"
            :label="props.row.runtime_profile"
          />
        </q-td>
      </template>

      <template v-slot:body-cell-state_scope="props">
        <q-td :props="props">
          <q-chip
            dense
            size="sm"
            :color="props.row.state_scope === 'user' ? 'teal-7' : 'grey-8'"
            text-color="white"
            :label="$t(`adminRuntimes.scope.${props.row.state_scope}`)"
          />
        </q-td>
      </template>

      <template v-slot:body-cell-env="props">
        <q-td :props="props">
          <span class="compact-label text-grey-5">{{ props.col.label }}</span>
          <span class="text-grey-5">{{ envCount(props.row.env) }}</span>
        </q-td>
      </template>

      <template v-slot:body-cell-actions="props">
        <q-td :props="props" class="profile-actions">
          <q-btn
            flat
            dense
            round
            icon="mdi-content-copy"
            :aria-label="t('runner.clone')"
            @click="clone(props.row)"
          >
            <q-tooltip>{{ t('runner.clone') }}</q-tooltip>
          </q-btn>
          <q-btn
            flat
            dense
            round
            icon="mdi-pencil"
            color="primary"
            :aria-label="t('common.edit')"
            @click="openEdit(props.row)"
          >
            <q-tooltip>{{ $t('common.edit') }}</q-tooltip>
          </q-btn>
          <q-btn
            flat
            dense
            round
            icon="mdi-delete"
            color="negative"
            :aria-label="t('common.delete')"
            :disable="props.row.is_builtin"
            @click="confirmDelete(props.row)"
          >
            <q-tooltip>
              {{ props.row.is_builtin ? $t('adminRuntimes.builtinLocked') : $t('common.delete') }}
            </q-tooltip>
          </q-btn>
        </q-td>
      </template>
    </q-table>

    <!-- Create / Edit Dialog -->
    <q-dialog v-model="showFormDialog" persistent>
      <q-card dark style="width: 760px; max-width: 96vw">
        <q-card-section>
          <div class="text-h6">
            {{ editing ? $t('adminRuntimes.editRuntime') : $t('adminRuntimes.createRuntime') }}
          </div>
        </q-card-section>

        <q-form @submit.prevent="save">
          <q-card-section class="profile-fields">
            <q-select
              v-if="presets.length && !emulator"
              :model-value="form.launcher"
              :options="launcherOptions"
              emit-value
              map-options
              outlined
              dense
              dark
              clearable
              :label="t('launchers.profile')"
              :hint="t(editing ? 'launchers.editHint' : 'launchers.presetHint')"
              @update:model-value="selectLauncher"
            >
              <template v-if="form.launcher" #prepend>
                <GameLauncherIcon :launcher="form.launcher" />
              </template>
              <template #option="{ itemProps, opt }">
                <q-item v-bind="itemProps">
                  <q-item-section avatar>
                    <GameLauncherIcon :launcher="opt.value" class="text-h6" />
                  </q-item-section>
                  <q-item-section>
                    <q-item-label>{{ opt.label }}</q-item-label>
                    <q-item-label v-if="opt.bound" caption>
                      {{ t('launchers.assigned', { name: opt.bound }) }}
                    </q-item-label>
                    <q-item-label v-else-if="opt.viaLutris" caption>{{
                      t('launchers.viaLutris')
                    }}</q-item-label>
                  </q-item-section>
                </q-item>
              </template>
            </q-select>
            <q-select
              v-if="!editing && !form.launcher && emulators.length"
              :model-value="emulator"
              :options="emulators"
              :option-label="emulatorLabel"
              option-value="name"
              outlined
              dense
              dark
              clearable
              :label="t('adminRuntimes.emulator')"
              :disable="
                !emulator && !!(form.name || form.kind || form.docker_image || envRows.length)
              "
              @update:model-value="selectEmulator"
            />
            <q-banner v-if="emulator" dense rounded class="bg-grey-10 text-grey-4">
              <template #avatar><q-icon name="mdi-controller-classic-outline" /></template>
              <strong>{{ emulatorLabel(emulator) }} · {{ t('adminRuntimes.experimental') }}</strong>
              <div v-if="emulator.name === 'switch2'">{{ t('adminRuntimes.homebrewOnly') }}</div>
              <div>{{ t('adminRuntimes.emulatorHint') }}</div>
              <code v-if="emulatorCommand" class="launcher-build">{{ emulatorCommand }}</code>
            </q-banner>
            <q-banner v-if="existingProfile" rounded dense class="bg-grey-10 text-grey-4">
              {{ t('launchers.existing', { name: existingProfile.name }) }}
              <template #action>
                <q-btn
                  flat
                  no-caps
                  color="primary"
                  :label="t('launchers.reuse')"
                  @click="reuseExisting"
                />
              </template>
            </q-banner>
            <q-banner v-if="form.launcher" dense rounded class="bg-grey-10 text-grey-4">
              <template #avatar><q-icon name="mdi-shield-account-outline" /></template>
              {{ t('launchers.visibility') }}
              <span v-if="usesStoreInstaller">
                {{ t('launchers.lutrisHint') }}
                <span v-if="form.launcher === 'itchio'">{{ t('launchers.itchHint') }}</span>
                <span v-if="form.launcher === 'epic-games-store'">{{
                  t('launchers.epicHint')
                }}</span>
              </span>
            </q-banner>
            <q-input
              v-model.trim="form.name"
              :readonly="!!emulator"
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
              :readonly="!!emulator"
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
            <q-banner
              v-if="selectedPreset?.base_image"
              dense
              rounded
              class="bg-grey-10 text-grey-4"
            >
              <template #avatar><q-icon name="mdi-gamepad-variant-outline" /></template>
              <div class="text-weight-medium">{{ t('launchers.inventory') }}</div>
              {{ t(hasScannerImage ? 'launchers.managedHint' : 'launchers.stockHint') }}
              <div v-if="launcherBuildCommand" class="q-mt-sm">
                {{ t('launchers.buildOnHost') }}
                <code class="launcher-build">{{ launcherBuildCommand }}</code>
              </div>
              <template #action>
                <q-btn
                  v-if="!hasScannerImage"
                  flat
                  no-caps
                  color="primary"
                  :label="t('launchers.enableScanner')"
                  @click="useLauncherImage(true)"
                />
                <q-btn
                  v-else
                  flat
                  no-caps
                  :label="t('launchers.useBase')"
                  @click="useLauncherImage(false)"
                />
              </template>
            </q-banner>
            <div class="profile-pair">
              <q-select
                v-model="form.runtime_profile"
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
                dense
                outlined
                dark
                emit-value
                map-options
                :label="$t('adminRuntimes.stateScope')"
                :hint="$t('adminRuntimes.stateScopeHint')"
              />
            </div>

            <q-separator dark />
            <RunnerSettings v-model="settings" :kind="form.kind" :profile="form.runtime_profile" />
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
                <q-btn
                  flat
                  dense
                  round
                  icon="mdi-close"
                  color="negative"
                  @click="removeEnvRow(i)"
                />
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
              :disable="Boolean(imageError || existingProfile)"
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
  </q-page>
</template>

<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import FloatingAddButton from 'src/shared/components/lists/FloatingAddButton.vue'
import { useRouter } from 'vue-router'
import GameLauncherIcon from 'src/features/gaming/launchers/GameLauncherIcon.vue'
import RunnerSettings from 'src/features/admin/game-runtimes/RunnerSettings.vue'
import {
  imageDefaults,
  imageRepository,
  runnerFields,
  validLimits,
} from 'src/features/admin/game-runtimes/runnerSettings'
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { logger } from 'src/shared/utils/logger'
import {
  listRuntimes,
  launcherPresets,
  emulatorPresets,
  createRuntime,
  updateRuntime,
  removeRuntime,
} from 'src/features/admin/game-runtimes/gameRuntimesService'

const { t } = useI18n()
const $q = useQuasar()

const DOCKER_IMAGE_PATTERN = /^[A-Za-z0-9._/:@-]+$/

const router = useRouter()
const loading = ref(true)
const failed = ref(false)
const saving = ref(false)
const deleting = ref(false)
const runtimes = ref([])
const presets = ref([])
const emulators = ref([])

const showFormDialog = ref(false)
const editing = ref(false)
const editGuid = ref(null)
const form = ref(emptyForm())
const envRows = ref([])

const showDeleteDialog = ref(false)
const runtimeToDelete = ref(null)

const runtimeProfileOptions = [
  { label: 'gow-app (generic launcher)', value: 'gow-app' },
  { label: 'gow-steam (Steam Big Picture)', value: 'gow-steam' },
  { label: 'none (raw container)', value: 'none' },
]
const stateScopeOptions = computed(() => [
  { label: t('adminRuntimes.scope.game'), value: 'game' },
  { label: t('adminRuntimes.scope.user'), value: 'user' },
])

const columns = computed(() => [
  { name: 'name', label: t('adminRuntimes.name'), field: 'name', align: 'left', sortable: true },
  { name: 'kind', label: t('adminRuntimes.kind'), field: 'kind', align: 'left', sortable: true },
  {
    name: 'docker_image',
    label: t('adminRuntimes.dockerImage'),
    field: 'docker_image',
    align: 'left',
  },
  {
    name: 'runtime_profile',
    label: t('adminRuntimes.runtimeProfile'),
    field: 'runtime_profile',
    align: 'left',
  },
  {
    name: 'state_scope',
    label: t('adminRuntimes.stateScope'),
    field: 'state_scope',
    align: 'left',
  },
  { name: 'env', label: t('adminRuntimes.env'), field: 'env', align: 'center' },
  { name: 'actions', label: t('common.actions'), align: 'center' },
])

const imageError = computed(() => validateDockerImage(form.value.docker_image))

function emptyForm() {
  return {
    launcher: null,
    name: '',
    kind: '',
    docker_image: '',
    runtime_profile: 'gow-app',
    state_scope: 'game',
    is_builtin: false,
  }
}

const emulator = computed(() =>
  form.value.kind === 'emulator'
    ? emulators.value.find((row) => row.name === form.value.name)
    : null,
)
function emulatorLabel(preset) {
  return preset ? preset.title + ' · ' + preset.emulator : ''
}
const emulatorCommand = computed(() => {
  const name = emulator.value?.name
  if (!name || !/^[a-z0-9]+$/.test(name)) return ''
  return `docker build --target ${name} -f images/retroarch/Containerfile -t ghcr.io/luebke-dev/streamarr-${name}:local images/retroarch`
})
function selectEmulator(preset) {
  if (!preset) {
    form.value = emptyForm()
    return
  }
  for (const field of presetFields) form.value[field] = preset[field]
}

const selectedPreset = computed(() =>
  presets.value.find((row) => row.launcher === form.value.launcher),
)
const hasScannerImage = computed(() => {
  const preset = selectedPreset.value
  if (!preset || form.value.runtime_profile !== 'gow-app') return false
  const image = imageRepository(form.value.docker_image).split('/').pop()
  return (
    preset.inventory_repositories?.includes(image) ??
    image === imageRepository(preset.docker_image).split('/').pop()
  )
})
const launcherBuildCommand = computed(() => {
  const preset = selectedPreset.value
  if (
    !hasScannerImage.value ||
    !preset?.base_image ||
    form.value.docker_image !== preset.docker_image
  )
    return ''
  if (!/^[a-z0-9][a-z0-9-]*$/.test(preset.launcher)) return ''
  return `python3 images/launchers/build.py ${preset.launcher}`
})

function useLauncherImage(withScanner) {
  const preset = selectedPreset.value
  if (!preset?.base_image) return
  form.value.docker_image = withScanner ? preset.docker_image : preset.base_image
  if (withScanner) form.value.runtime_profile = preset.runtime_profile
}
const launcherOptions = computed(() =>
  presets.value.map(({ launcher, title, env }) => {
    const assigned = runtimes.value.find((row) => row.launcher === launcher)
    return {
      label: title,
      value: launcher,
      bound: assigned?.name,
      viaLutris: !!env?.LUTRIS_ARGS,
      disable: !!assigned && assigned.guid !== editGuid.value,
    }
  }),
)
const existingProfile = computed(() => {
  if (editing.value || !selectedPreset.value || !matchesPreset(selectedPreset.value)) return
  return runtimes.value.find((row) => row.name === form.value.name && !row.launcher)
})

function reuseExisting() {
  const key = form.value.launcher
  openEdit(existingProfile.value)
  form.value.launcher = key
}

function launcherName(key) {
  return presets.value.find((row) => row.launcher === key)?.title || key
}

const presetFields = ['name', 'kind', 'docker_image', 'runtime_profile', 'state_scope']

function matchesPreset(preset) {
  const env = collectEnv()
  return (
    presetFields.every((field) => form.value[field] === preset[field]) &&
    Object.keys(env).length === Object.keys(preset.env).length &&
    Object.entries(preset.env).every(([key, value]) => env[key] === value)
  )
}

function selectLauncher(key) {
  const untouched = selectedPreset.value
    ? matchesPreset(selectedPreset.value)
    : matchesPreset({ ...emptyForm(), env: {} }) && !envRows.value.length
  form.value.launcher = key
  // Changing publication must never overwrite a configured container or login.
  if (editing.value || !untouched) return
  const preset = selectedPreset.value
  form.value = emptyForm()
  envRows.value = []
  if (!preset) return
  for (const field of ['launcher', ...presetFields]) {
    form.value[field] = preset[field]
  }
  envRows.value = loadEnvRows(preset.env)
}

function envCount(env) {
  const n = env && typeof env === 'object' ? Object.keys(env).length : 0
  return n === 1 ? t('adminRuntimes.oneVar') : t('adminRuntimes.nVars', { n })
}

function validateDockerImage(value) {
  const image = String(value || '').trim()
  if (!image) return ''
  const invalid =
    image.length > 255 ||
    /^[-/:]/.test(image) ||
    image.endsWith('/') ||
    image.includes('//') ||
    image.includes('..') ||
    !DOCKER_IMAGE_PATTERN.test(image)
  return invalid ? t('adminRuntimes.invalidDockerImage') : ''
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
  runnerFields(form.value.kind, form.value.runtime_profile, collectEnv()),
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

const usesStoreInstaller = computed(() => {
  const uri = selectedPreset.value?.env?.LUTRIS_ARGS
  return Boolean(uri && uri === settings.value.LUTRIS_ARGS)
})

function clone(row) {
  openEdit(row)
  editing.value = false
  editGuid.value = null
  form.value.name = ''
  form.value.launcher = null
  form.value.is_builtin = false
}

const load = async () => {
  loading.value = true
  failed.value = false
  try {
    const [rows, options, consoles] = await Promise.all([
      listRuntimes(),
      launcherPresets(),
      emulatorPresets(),
    ])
    emulators.value = consoles
    runtimes.value = rows
    presets.value = options
    // Consume this once, even when reloading or revisiting the history entry.
    const { history } = router.options
    const key = history.state?.launcherPreset
    if (typeof key === 'string') {
      history.replace(history.location, { launcherPreset: null })
      if (!presets.value.some((preset) => preset.launcher === key)) return
      const current = rows.find((row) => row.launcher === key)
      if (current) openEdit(current)
      else {
        openCreate()
        selectLauncher(key)
      }
      return
    }
    const image = history.state?.profileImage
    if (typeof image === 'string') {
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
    name: row.name,
    kind: row.kind,
    docker_image: row.docker_image,
    runtime_profile: row.runtime_profile,
    state_scope: row.state_scope,
    is_builtin: row.is_builtin,
  }
  envRows.value = loadEnvRows(row.env)
  showFormDialog.value = true
}

async function save() {
  if (existingProfile.value || validateDockerImage(form.value.docker_image)) return
  if (!validLimits(settings.value))
    return $q.notify({ type: 'negative', message: t('runner.invalid') })
  saving.value = true
  try {
    const payload = {
      launcher: form.value.launcher,
      kind: form.value.kind,
      docker_image: form.value.docker_image,
      runtime_profile: form.value.runtime_profile,
      state_scope: form.value.state_scope,
      env: collectEnv(),
    }
    if (editing.value) {
      // Don't send `name` for builtins (backend rejects renaming them).
      if (!form.value.is_builtin) payload.name = form.value.name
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
.runtime-image {
  font-size: 0.8rem;
  color: #b0bec5;
  word-break: break-all;
}
.launcher-build {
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
/* Keep one set of sortable rows and actions at every drawer width. */
.profiles {
  container-type: inline-size;
  overflow: hidden;
}
.profiles :deep(tbody td:not(.profile-actions)) {
  white-space: normal;
  overflow-wrap: anywhere;
}
.profiles :deep(.profile-actions) {
  white-space: nowrap;
}
.compact-label {
  display: none;
}
@container (max-width: 1030px) {
  .profiles :deep(.q-table),
  .profiles :deep(thead),
  .profiles :deep(tbody) {
    display: block;
  }
  .profiles :deep(thead tr) {
    display: flex;
  }
  .profiles :deep(th.sortable) {
    flex: 1;
  }
  .profiles :deep(th:not(.sortable)) {
    display: none;
  }
  .profiles :deep(tbody tr) {
    height: auto;
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(104px, 0.6fr);
    gap: 8px;
    align-items: center;
    padding: 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.12);
  }
  .profiles :deep(tbody td) {
    height: auto;
    padding: 0;
    border: 0;
    text-align: left;
  }
  .profiles :deep(.profile-image) {
    grid-column: 1 / -1;
  }
  .compact-label {
    display: block;
    font-size: 0.75rem;
  }
}
</style>
