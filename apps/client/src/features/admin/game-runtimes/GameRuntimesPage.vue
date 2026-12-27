<template>
  <q-page class="admin-config">
    <FloatingAddButton :label="t('adminRuntimes.createRuntime')" @click="openCreate" />

    <q-banner v-if="failed" rounded class="bg-grey-10 text-warning" role="alert">
      {{ t('adminRuntimes.loadFailed') }}
    </q-banner>
    <div v-else-if="loading" class="flex flex-center" style="min-height: 400px">
      <q-spinner color="primary" size="3em" />
    </div>

    <div v-else class="profiles">
      <section>
        <h2>{{ t('adminRuntimes.runners') }}</h2>
        <p>{{ t('adminRuntimes.runnerHelp') }}</p>
        <q-list class="profile-list">
          <q-item v-for="row in runners" :key="row.guid" class="admin-card profile">
            <q-item-section avatar>
              <q-icon :name="runnerIcon(row.kind)" size="25px" />
            </q-item-section>
            <q-item-section>
              <q-item-label class="text-weight-medium">{{ row.name }}</q-item-label>
              <q-item-label caption class="text-grey-5">
                {{ row.kind }} · {{ t('adminRuntimes.scope.' + row.state_scope) }}
              </q-item-label>
              <code class="runtime-image" :title="row.docker_image">{{
                compactImage(row.docker_image)
              }}</code>
            </q-item-section>
            <q-item-section side>
              <div class="row no-wrap">
                <q-btn
                  flat
                  dense
                  round
                  icon="mdi-pencil"
                  :aria-label="t('common.edit')"
                  @click="openEdit(row)"
                />
                <q-btn
                  flat
                  dense
                  round
                  icon="mdi-dots-vertical"
                  :aria-label="t('adminRuntimes.actions')"
                >
                  <q-menu auto-close>
                    <q-list>
                      <q-item clickable @click="clone(row)">
                        <q-item-section avatar><q-icon name="mdi-content-copy" /></q-item-section>
                        <q-item-section>{{ t('runner.clone') }}</q-item-section>
                      </q-item>
                      <q-item
                        v-if="!row.is_builtin"
                        clickable
                        :disable="inUse(row)"
                        @click="confirmDelete(row)"
                      >
                        <q-item-section avatar><q-icon name="mdi-delete-outline" /></q-item-section>
                        <q-item-section>{{ t('common.delete') }}</q-item-section>
                      </q-item>
                    </q-list>
                  </q-menu>
                </q-btn>
              </div>
            </q-item-section>
          </q-item>
        </q-list>
      </section>
      <section>
        <div class="row items-center justify-between q-gutter-sm">
          <h2>{{ t('adminLibrary.allowedLaunchers') }}</h2>
          <q-btn
            flat
            no-caps
            icon-right="mdi-chevron-right"
            to="/admin/libraries/games?section=offerings"
            :label="t('adminRuntimes.manageStores')"
          />
        </div>
        <p>{{ t('adminRuntimes.bindingHelp') }}</p>
        <q-list class="profile-list">
          <q-item
            v-for="row in bindings"
            :key="row.guid"
            class="admin-card profile"
            clickable
            @click="openEdit(row)"
          >
            <q-item-section avatar>
              <GameLauncherIcon :launcher="row.launcher" class="text-h5" />
            </q-item-section>
            <q-item-section>
              <q-item-label class="text-weight-medium">{{
                launcherName(row.launcher)
              }}</q-item-label>
              <q-item-label caption class="text-grey-5">
                {{ runnerFor(row)?.name || row.name }}
                <span v-if="!row.launcher_enabled"> · {{ t('adminRuntimes.inactive') }}</span>
              </q-item-label>
            </q-item-section>
            <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
          </q-item>
        </q-list>
      </section>
    </div>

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
                <strong
                  >{{ emulatorLabel(emulator) }} · {{ t('adminRuntimes.experimental') }}</strong
                >
                <div v-if="emulator.name === 'switch2'">{{ t('adminRuntimes.homebrewOnly') }}</div>
                <div>{{ t('adminRuntimes.emulatorHint') }}</div>
                <code v-if="emulatorCommand" class="launcher-build">{{ emulatorCommand }}</code>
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
                :readonly="!!emulator || form.is_builtin"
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
                  dense
                  outlined
                  dark
                  emit-value
                  map-options
                  :label="$t('adminRuntimes.stateScope')"
                  :hint="$t('adminRuntimes.stateScopeHint')"
                />
              </div>
            </template>
            <q-separator dark />
            <RunnerSettings
              v-model="settings"
              :kind="fieldKind"
              :profile="form.runtime_profile"
              :inherited="runnerFor(form)?.env"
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
  emulatorPresets,
  createRuntime,
  updateRuntime,
  removeRuntime,
} from 'src/features/admin/game-runtimes/gameRuntimesService'

const { t } = useI18n()
const $q = useQuasar()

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

const runners = computed(() => runtimes.value.filter((row) => !row.launcher))
const bindings = computed(() => runtimes.value.filter((row) => row.launcher))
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
function compactImage(image) {
  // Keep the full immutable reference in the editor and hover title.
  return image.replace(/@sha256:([a-f0-9]{12})[a-f0-9]{52}$/i, ' · $1')
}
function runnerIcon(kind) {
  return (
    {
      linux: 'mdi-linux',
      wine: 'mdi-microsoft-windows',
      libretro: 'mdi-controller-classic-outline',
      emulator: 'mdi-gamepad-variant-outline',
    }[kind] || 'mdi-cube-outline'
  )
}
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
  return `python3 images/runners/build.py ${name}`
})
function selectEmulator(preset) {
  if (!preset) {
    form.value = emptyForm()
    return
  }
  for (const field of presetFields) form.value[field] = preset[field]
}

function launcherName(key) {
  return presets.value.find((row) => row.launcher === key)?.title || key
}

const presetFields = ['name', 'kind', 'docker_image', 'runtime_profile', 'state_scope']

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
    runner_guid: row.runner_guid ?? null,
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
.runtime-image {
  font-size: 0.8rem;
  color: #b0bec5;
  margin-top: 6px;
  line-height: 1.4;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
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
.profiles {
  display: grid;
  gap: 30px;
  max-width: 1000px;
  margin: 0 auto;
  padding-bottom: 90px;
}
.profiles h2 {
  font-size: 1.2rem;
  font-weight: 600;
  line-height: 1.4;
  margin: 0;
}
.profiles p {
  color: #b0b3bc;
  margin: 8px 0 16px;
}
.profile-list {
  display: grid;
  gap: 10px;
}
.profile {
  padding: 16px;
  border-radius: 14px;
}
.profile .q-item__section--avatar {
  min-width: 42px;
}
@media (max-width: 520px) {
  .profile {
    padding: 14px 10px;
  }
  .profile .q-item__section--side {
    padding-left: 4px;
  }
}
</style>
