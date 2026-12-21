<template>
  <q-page class="q-pa-md">
    <RunnerHosts @use-image="createFromImage" />
    <div class="row items-center justify-between q-mb-md q-gutter-y-sm">
      <div>
        <div class="text-h4">{{ $t('adminRuntimes.title') }}</div>
        <div class="text-caption text-grey-5">{{ $t('adminRuntimes.subtitle') }}</div>
      </div>
      <q-btn
        color="primary"
        icon="mdi-plus"
        :label="$t('adminRuntimes.createRuntime')"
        no-caps
        @click="openCreate"
      />
    </div>

    <q-card v-if="idle" flat bordered dark class="q-mb-md">
      <q-card-section class="row items-center q-col-gutter-md">
        <div class="col-12 col-md">
          <q-toggle
            v-model="idle.enabled"
            :label="t('adminRuntimes.inactivity')"
            :disable="idleSaving"
          />
          <div class="text-caption text-grey-5 q-ml-sm">
            {{ t('adminRuntimes.inactivityHint') }}
          </div>
        </div>
        <div class="col col-md-3">
          <q-input
            v-model.number="idle.minutes"
            dense
            outlined
            dark
            type="number"
            min="1"
            max="1440"
            :label="t('adminRuntimes.idleMinutes')"
            :disable="!idle.enabled || idleSaving"
            :error="idle.enabled && !validMinutes"
            :error-message="t('adminRuntimes.idleRange')"
            hide-bottom-space
          />
        </div>
        <div class="col-auto">
          <q-btn
            color="primary"
            no-caps
            :label="t('common.save')"
            :loading="idleSaving"
            :disable="!idleChanged || (idle.enabled && !validMinutes)"
            @click="saveIdle"
          />
        </div>
      </q-card-section>
    </q-card>

    <!-- Loading State -->
    <div v-if="loading" class="flex flex-center" style="min-height: 400px">
      <q-spinner color="primary" size="3em" />
    </div>

    <!-- Runtimes List -->
    <q-table
      v-else
      class="profiles"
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
          <q-card-section class="q-gutter-md">
            <q-input
              v-model.trim="form.name"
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
            <div class="row q-col-gutter-md">
              <q-select
                class="col-12 col-sm-6"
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
                class="col-12 col-sm-6"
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

          <q-card-actions align="right" class="q-pa-md">
            <q-btn flat :label="$t('common.cancel')" color="grey-7" v-close-popup />
            <q-btn
              type="submit"
              :label="$t('common.save')"
              color="primary"
              :loading="saving"
              :disable="Boolean(imageError)"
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
import RunnerHosts from 'src/components/admin/RunnerHosts.vue'
import RunnerSettings from 'src/components/admin/RunnerSettings.vue'
import { imageDefaults, runnerFields, validLimits } from 'src/components/admin/runnerSettings'
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { logger } from 'src/utils/logger'
import {
  getInactivitySettings,
  saveInactivitySettings,
  listRuntimes,
  createRuntime,
  updateRuntime,
  removeRuntime,
} from 'src/services/gameRuntimesService'

const { t } = useI18n()
const $q = useQuasar()

const DOCKER_IMAGE_PATTERN = /^[A-Za-z0-9._/:@-]+$/

const loading = ref(false)
const saving = ref(false)
const deleting = ref(false)
const runtimes = ref([])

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
    name: '',
    kind: '',
    docker_image: '',
    runtime_profile: 'gow-app',
    state_scope: 'game',
    is_builtin: false,
  }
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

function clone(row) {
  openEdit(row)
  editing.value = false
  editGuid.value = null
  form.value.name = ''
  form.value.is_builtin = false
}

const load = async () => {
  loading.value = true
  try {
    runtimes.value = await listRuntimes()
  } catch (error) {
    logger.error('Error loading game runtimes:', error)
    $q.notify({ type: 'negative', message: t('adminRuntimes.loadFailed') })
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
  if (validateDockerImage(form.value.docker_image)) return
  if (!validLimits(settings.value))
    return $q.notify({ type: 'negative', message: t('runner.invalid') })
  saving.value = true
  try {
    const payload = {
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
    $q.notify({ type: 'positive', message: t('adminRuntimes.saved') })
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

const idle = ref(null)
const savedIdle = ref(null)
const idleSaving = ref(false)
const validMinutes = computed(() => {
  const minutes = idle.value.minutes
  return Number.isInteger(minutes) && minutes >= 1 && minutes <= 1440
})
const idleChanged = computed(
  () =>
    idle.value.enabled !== savedIdle.value.enabled ||
    idle.value.minutes !== savedIdle.value.minutes,
)

async function saveIdle() {
  idleSaving.value = true
  try {
    savedIdle.value = await saveInactivitySettings({
      enabled: idle.value.enabled,
      minutes: validMinutes.value ? idle.value.minutes : savedIdle.value.minutes,
    })
    idle.value = { ...savedIdle.value }
    $q.notify({ type: 'positive', message: t('adminRuntimes.saved') })
  } catch {
    $q.notify({ type: 'negative', message: t('adminRuntimes.saveFailed') })
  } finally {
    idleSaving.value = false
  }
}

onMounted(async () => {
  load()
  try {
    savedIdle.value = await getInactivitySettings()
    idle.value = { ...savedIdle.value }
  } catch {
    $q.notify({ type: 'negative', message: t('adminRuntimes.loadFailed') })
  }
})
</script>

<style scoped>
.runtime-image {
  font-size: 0.8rem;
  color: #b0bec5;
  word-break: break-all;
}
/* Keep one set of sortable rows and actions at every drawer width. */
.profiles {
  container-type: inline-size;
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
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px;
    align-items: center;
    padding: 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.12);
  }
  .profiles :deep(tbody td) {
    height: auto;
    padding: 0;
    border: 0;
    white-space: normal;
    overflow-wrap: anywhere;
    text-align: left;
  }
  .profiles :deep(.profile-image) {
    grid-column: 1 / -1;
  }
  .profiles :deep(.profile-actions) {
    white-space: nowrap;
  }
  .compact-label {
    display: block;
    font-size: 0.75rem;
  }
}
</style>
