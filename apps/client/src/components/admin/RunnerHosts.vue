<template>
  <div class="q-mb-lg runner-pool">
    <div class="row items-center q-col-gutter-md q-mb-md">
      <div class="col-12 col-sm">
        <h1 class="text-h4 q-ma-none">Lightrays</h1>
        <div class="text-caption text-grey-5">{{ t('hosts.intro') }}</div>
      </div>
      <div class="col-auto">
        <q-btn
          round
          flat
          icon="mdi-refresh"
          :aria-label="t('runner.refresh')"
          :loading="busy"
          :disable="dirty"
          @click="load()"
        />
        <q-btn
          color="primary"
          no-caps
          icon="mdi-server-plus"
          :label="t('hosts.add')"
          :disable="busy || dirty"
          @click="dialog = 'add'"
        />
      </div>
    </div>

    <q-banner v-if="issue && !dialog" rounded class="bg-transparent text-amber" role="alert">
      {{ t('hosts.' + issue) }}
    </q-banner>
    <q-skeleton v-if="busy && !rows.length" type="rect" height="250px" />
    <div v-if="current" class="panels">
      <q-list dark bordered separator class="runner-list rounded-borders">
        <q-item
          v-for="row in rows"
          :key="row.id"
          clickable
          :active="current.id === row.id"
          active-class="selected"
          :disable="busy || (dirty && current.id !== row.id)"
          @click="select(row)"
        >
          <q-item-section avatar>
            <q-icon name="mdi-server" :color="row.capabilities ? 'primary' : 'grey-6'" />
          </q-item-section>
          <q-item-section>
            <q-item-label class="text-weight-medium ellipsis" :title="label(row)">{{
              label(row)
            }}</q-item-label>
            <q-item-label
              v-if="duplicateNames.has(label(row))"
              caption
              class="host-origin text-grey-5"
              >{{ row.url }}</q-item-label
            >
            <q-item-label caption class="text-grey-5">
              {{
                t(
                  'hosts.' +
                    (!row.capabilities ? 'offline' : row.roles.length ? 'online' : 'drain'),
                )
              }}
              <span v-if="row.capabilities" class="text-no-wrap">
                · {{ t('hosts.gpuCount', row.capabilities.devices.length) }}
              </span>
            </q-item-label>
          </q-item-section>
          <q-item-section side v-if="row.id === current.id">
            <q-icon name="mdi-chevron-right" color="primary" />
          </q-item-section>
        </q-item>
      </q-list>
      <section>
        <q-card flat dark bordered class="q-mb-md">
          <q-form @submit.prevent="save" class="host-form">
            <q-card-section>
              <div class="row items-center q-gutter-x-sm">
                <div class="text-h6 col ellipsis">{{ label(current) }}</div>
                <q-badge v-if="current.builtin" outline color="primary">{{
                  t('hosts.builtIn')
                }}</q-badge>
                <q-btn
                  v-else
                  flat
                  round
                  size="sm"
                  icon="mdi-delete-outline"
                  :disable="busy || dirty || !canRemove"
                  :aria-label="t('hosts.remove')"
                  @click="dialog = 'delete'"
                >
                  <q-tooltip>{{ t(canRemove ? 'hosts.remove' : 'hosts.emptyFirst') }}</q-tooltip>
                </q-btn>
              </div>
              <div class="text-caption text-grey-5 ellipsis">{{ current.url }}</div>
              <div v-if="caps" class="summary text-caption q-mt-md">
                <span v-for="item in loadItems" :key="item.key">
                  <q-icon :name="item.icon" size="18px" />
                  {{ t('hosts.' + item.key) }} <strong>{{ caps[item.key] }}</strong>
                </span>
              </div>
              <div v-else class="text-amber text-caption q-mt-sm">{{ t('hosts.offlineHint') }}</div>
              <q-input
                v-model.trim="draft.name"
                dark
                dense
                outlined
                class="q-mt-md"
                :label="t('hosts.alias')"
                maxlength="80"
                :disable="busy"
                :placeholder="caps?.hostname"
                hide-bottom-space
              />
            </q-card-section>
            <q-separator />
            <q-card-section>
              <div class="text-subtitle1 text-weight-medium">{{ t('hosts.tasks') }}</div>
              <div class="text-caption text-grey-5">{{ t('hosts.tasksHint') }}</div>
              <div class="role-grid q-mt-md">
                <div v-for="role in roles" :key="role" class="task">
                  <q-toggle
                    v-model="draft.roles"
                    :val="role"
                    :label="t('hosts.' + role)"
                    color="primary"
                    :disable="busy || (!caps && !current.roles.includes(role))"
                  />
                  <div class="text-caption text-grey-5">{{ t('hosts.' + role + 'Hint') }}</div>
                  <div
                    v-if="caps && draft.roles.includes(role) && !caps.roles.includes(role)"
                    class="text-caption text-amber"
                  >
                    {{ t('hosts.notReady') }}
                  </div>
                </div>
              </div>
            </q-card-section>
            <q-separator />
            <q-card-section>
              <div class="text-subtitle1 text-weight-medium">{{ t('hosts.devices') }}</div>
              <p class="text-caption text-grey-5 q-mb-sm">{{ t('hosts.autoHint') }}</p>
              <q-list v-if="caps?.devices.length" separator dense>
                <q-item v-for="gpu in caps.devices" :key="gpu.id" class="q-px-none q-py-sm">
                  <q-item-section avatar
                    ><q-icon name="mdi-expansion-card-variant"
                  /></q-item-section>
                  <q-item-section>
                    <q-item-label class="text-weight-medium">
                      {{ gpuLabel(caps.devices, gpu) }}
                      <span v-if="gpu.memory"> · {{ (gpu.memory / 1024).toFixed(1) }} GiB</span>
                    </q-item-label>
                    <q-item-label caption class="text-grey-5">
                      {{ gpu.roles.map((k) => t('hosts.' + k)).join(' · ') || t('hosts.noTasks') }}
                      <span v-if="gpu.encoder"> · {{ gpu.encoder.toUpperCase() }}</span>
                    </q-item-label>
                    <GpuCodecs :device="gpu" />
                  </q-item-section>
                </q-item>
              </q-list>
              <div v-else-if="caps" class="text-caption text-grey-4">{{ t('hosts.noGpu') }}</div>
              <div class="role-grid q-mt-md">
                <q-select
                  v-for="role in ['gaming', 'video']"
                  :key="role"
                  outlined
                  dense
                  dark
                  emit-value
                  map-options
                  v-model="draft[role + '_gpu']"
                  :label="t('hosts.' + role + 'Gpu')"
                  :options="choices(role)"
                  :disable="busy || !caps || !draft.roles.includes(role)"
                />
                <q-input
                  v-model.number="draft.max_transcodes"
                  type="number"
                  outlined
                  dense
                  dark
                  min="0"
                  max="64"
                  step="1"
                  :label="t('hosts.limit')"
                  :hint="t('hosts.limitHint')"
                  :disable="busy || !draft.roles.includes('video')"
                />
                <div class="text-caption text-grey-5" v-if="caps && caps.roles.includes('video')">
                  <q-icon name="mdi-movie-open-outline" size="18px" />
                  {{ t(caps.containers ? 'hosts.sibling' : 'hosts.bundled') }}
                </div>
              </div>
            </q-card-section>
            <q-card-actions align="right" class="q-pa-md q-pt-none">
              <q-btn
                flat
                no-caps
                :label="t('common.cancel')"
                :disable="!dirty || busy"
                @click="select(current)"
              />
              <q-btn
                unelevated
                color="primary"
                no-caps
                type="submit"
                :label="t('common.save')"
                :loading="busy"
                :disable="!dirty || !valid"
              />
            </q-card-actions>
          </q-form>
        </q-card>
        <RunnerInventory
          v-if="caps"
          :host="current.id"
          :gaming="draft.roles.includes('gaming') || caps.games > 0"
          :key="current.id"
          @use-image="emit('use-image', $event)"
          @saved="updatedDefaults"
        />
      </section>
    </div>
    <q-dialog :model-value="Boolean(dialog)" :persistent="busy" @hide="close">
      <q-card dark class="dialog">
        <q-form @submit.prevent="submitDialog">
          <q-card-section>
            <h2 class="text-h6 q-ma-none">
              {{ t(dialog === 'add' ? 'hosts.add' : 'hosts.remove') }}
            </h2>
            <template v-if="dialog === 'add'">
              <p class="text-grey-4 text-body2 q-mt-sm">{{ t('hosts.registrationHint') }}</p>
              <q-input
                class="q-mb-md"
                dark
                dense
                outlined
                required
                autofocus
                maxlength="80"
                :disable="busy"
                :label="t('hosts.alias')"
                v-model.trim="registration.name"
                autocomplete="off"
              />
              <q-input
                class="q-mb-md"
                dark
                dense
                outlined
                required
                type="url"
                maxlength="320"
                :disable="busy"
                :label="t('hosts.address')"
                v-model.trim="registration.url"
                placeholder="https://runner.example.org"
              />
              <q-input
                dark
                dense
                outlined
                required
                type="password"
                minlength="32"
                maxlength="1024"
                :disable="busy"
                :label="t('hosts.secret')"
                v-model.trim="registration.secret"
                autocomplete="new-password"
              />
              <div class="text-caption text-grey-5 q-mt-md">{{ t('hosts.keyHint') }}</div>
            </template>
            <p v-else-if="current" class="q-mt-sm">
              {{ t('hosts.confirm', { name: label(current) }) }}
            </p>
            <p v-if="issue" class="text-amber q-mt-md" role="alert">{{ t('hosts.' + issue) }}</p>
          </q-card-section>
          <q-card-actions align="right" class="q-pa-md">
            <q-btn flat no-caps :disable="busy" :label="t('common.cancel')" v-close-popup />
            <q-btn
              unelevated
              type="submit"
              no-caps
              :loading="busy"
              :color="dialog === 'add' ? 'primary' : 'negative'"
              :label="t(dialog === 'add' ? 'hosts.pair' : 'hosts.remove')"
            />
          </q-card-actions>
        </q-form>
      </q-card>
    </q-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import {
  listRunnerHosts,
  addRunnerHost,
  updateRunnerHost,
  removeRunnerHost,
} from 'src/services/gameRuntimesService'
import RunnerInventory from './RunnerInventory.vue'
import GpuCodecs from '../GpuCodecs.vue'
import { gpuLabel, gpuChoices, useGpuRefresh } from '../gpuChoices'
const emit = defineEmits(['use-image'])
const { t } = useI18n()
const $q = useQuasar()
const rows = ref([])
const current = ref(null)
const draft = ref(null)
const dialog = ref('')
const issue = ref('')
const busy = ref(false)
const registration = ref({})
const roles = ['files', 'analysis', 'video', 'gaming']
const loadItems = [
  { key: 'transcodes', icon: 'mdi-movie-play' },
  { key: 'analysis', icon: 'mdi-magnify' },
  { key: 'games', icon: 'mdi-controller' },
]
const caps = computed(() => current.value?.capabilities)
const valid = computed(
  () =>
    Number.isInteger(draft.value?.max_transcodes) &&
    draft.value.max_transcodes >= 0 &&
    draft.value.max_transcodes <= 64,
)
const canRemove = computed(
  () =>
    current.value &&
    !current.value.builtin &&
    !current.value.roles.length &&
    !loadItems.some(({ key }) => caps.value?.[key] > 0),
)
function policy(item) {
  const { id, name, gaming_gpu, video_gpu, max_transcodes, revision } = item
  return {
    id,
    name,
    roles: [...item.roles].sort(),
    gaming_gpu,
    video_gpu,
    max_transcodes,
    revision,
  }
}
const dirty = computed(
  () =>
    current.value && JSON.stringify(policy(current.value)) !== JSON.stringify(policy(draft.value)),
)
function label(row) {
  return row.name || row.capabilities?.hostname || (row.builtin ? 'Lightrays' : row.url)
}
// Factory hostnames are often identical on freshly installed machines.
const duplicateNames = computed(() => {
  const names = new Set()
  const duplicates = new Set()
  for (const host of rows.value) {
    const name = label(host)
    if (names.has(name)) duplicates.add(name)
    names.add(name)
  }
  return duplicates
})
function choices(role) {
  return gpuChoices(caps.value?.devices || [], role, t, draft.value[role + '_gpu'])
}
function select(item) {
  issue.value = ''
  current.value = item
  draft.value = item ? policy(item) : null
}
function updatedDefaults(settings) {
  if (caps.value) caps.value.hostname = settings.hostname
}
function close() {
  registration.value = {}
  dialog.value = ''
  issue.value = ''
}
async function load() {
  busy.value = true
  issue.value = ''
  try {
    rows.value = await listRunnerHosts()
    select(rows.value.find((h) => h.id === current.value?.id) || rows.value[0])
  } catch {
    issue.value = 'loadError'
  } finally {
    busy.value = false
  }
}
async function save() {
  if (!valid.value || !dirty.value || busy.value) return
  busy.value = true
  issue.value = ''
  try {
    const updated = await updateRunnerHost(policy(draft.value))
    rows.value = rows.value.map((row) => (row.id === updated.id ? updated : row))
    select(updated)
    $q?.notify?.({ type: 'positive', message: t('common.saved') })
  } catch (e) {
    issue.value = e.response?.status === 409 ? 'stale' : 'saveError'
  } finally {
    busy.value = false
  }
}
async function submitDialog() {
  if (busy.value || !dialog.value || (dialog.value === 'delete' && !canRemove.value)) return
  busy.value = true
  const add = dialog.value === 'add'
  try {
    if (add) {
      const host = await addRunnerHost({ ...registration.value })
      rows.value.push(host)
      select(host)
    } else {
      await removeRunnerHost(current.value.id)
      rows.value = rows.value.filter((item) => item.id !== current.value.id)
      select(rows.value[0])
    }
    close()
  } catch (e) {
    // Never leave an entered signing key in a failed dialog.
    registration.value.secret = ''
    issue.value = add ? (e.response?.status === 409 ? 'alreadyExists' : 'pairError') : 'emptyFirst'
  } finally {
    busy.value = false
  }
}
useGpuRefresh(
  () => caps.value?.devices,
  async () => {
    const item = current.value
    if (busy.value || !item) return
    const fresh = (await listRunnerHosts()).find((h) => h.id === item.id)
    // Never replace an in-progress edit, even if another admin saved changes.
    if (!busy.value && current.value === item && fresh?.capabilities) {
      item.capabilities = fresh.capabilities
    }
  },
)
onMounted(load)
</script>
<style scoped>
.panels {
  display: grid;
  grid-template-columns: minmax(230px, 1fr) minmax(0, 3fr);
  gap: 18px;
  align-items: start;
}
.runner-list {
  overflow: hidden;
}
.runner-list :deep(.q-item__section--avatar) {
  min-width: 38px;
  padding-right: 10px;
}
.runner-list :deep(.q-item__section--side:last-child) {
  padding-left: 4px;
}
.host-origin {
  overflow-wrap: anywhere;
}
.selected {
  background: rgba(var(--q-primary-rgb, 83, 168, 250), 0.1);
  box-shadow: inset 3px 0 var(--q-primary);
}
.role-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.summary,
.summary span {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.summary {
  gap: 12px 24px;
}
.task {
  padding: 8px 12px 12px;
  border-radius: 9px;
  background: #ffffff06;
  border: 1px solid #ffffff0f;
}
.task .q-toggle {
  margin-left: -9px;
  font-weight: 500;
}
.dialog {
  width: 465px;
  max-width: 95vw;
}
@media (max-width: 1050px) {
  .panels {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .role-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
