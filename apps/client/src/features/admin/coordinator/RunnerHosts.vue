<template>
  <div class="runner-pool" :class="{ single: !caps }">
    <FloatingAddButton
      :label="t('hosts.add')"
      :disable="busy || hasChanges"
      @click="openDialog('add')"
    />

    <RunnerTranscodingDefaults
      ref="defaults"
      :initially-open="showDefaults"
      :disabled="Boolean(action || dirty || editingDefaults)"
      @saved="showSaved"
    />

    <q-banner v-if="issue === 'loadError'" rounded class="bg-grey-10 text-warning" role="alert">
      {{ t('hosts.loadError') }}
    </q-banner>
    <q-skeleton v-if="busy && !rows.length" type="rect" height="250px" />
    <div v-else-if="!rows.length && !issue" class="admin-card empty">
      <q-icon name="mdi-server-network-off" size="32px" />
      {{ t('hosts.empty') }}
    </div>

    <template v-if="current">
      <q-list v-if="rows.length > 1" class="runner-list" :aria-label="t('hosts.select')">
        <q-item
          v-for="row in rows"
          :key="row.id"
          clickable
          role="button"
          :aria-pressed="current.id === row.id"
          :active="current.id === row.id"
          active-class="selected"
          :disable="busy || (hasChanges && current.id !== row.id)"
          @click="switchHost(row)"
        >
          <q-item-section>
            <q-item-label class="text-weight-medium ellipsis" :title="label(row)">{{
              label(row)
            }}</q-item-label>
            <q-item-label v-if="duplicateNames.has(label(row))" caption class="host-origin">{{
              row.url
            }}</q-item-label>
            <q-item-label caption class="host-state">
              <span :class="['dot', status(row)]" />
              {{ t('hosts.' + status(row)) }}
              <span v-if="row.capabilities">
                · {{ t('hosts.gpuCount', row.capabilities.devices.length) }}</span
              >
            </q-item-label>
          </q-item-section>
          <q-item-section v-if="current.id === row.id" side>
            <q-icon name="mdi-check" color="primary" size="20px" />
          </q-item-section>
        </q-item>
      </q-list>

      <q-form
        class="host-form"
        :inert="defaults?.hasChanges || defaults?.saving"
        @submit.prevent="save"
      >
        <section class="admin-card overview">
          <div class="identity">
            <q-icon class="host-icon" name="mdi-server-network" size="24px" />
            <div class="host-name">
              <div class="row items-center q-gutter-x-xs">
                <q-input
                  v-if="renaming"
                  v-model.trim="draft.name"
                  dark
                  dense
                  outlined
                  autofocus
                  class="col"
                  :label="t('hosts.alias')"
                  maxlength="80"
                  :disable="busy"
                  :placeholder="caps?.hostname"
                  hide-bottom-space
                  @keydown.esc.prevent.stop="cancelRename"
                />
                <h2 v-else>{{ label(current) }}</h2>
                <q-btn
                  v-if="!renaming"
                  flat
                  round
                  dense
                  size="sm"
                  icon="mdi-pencil-outline"
                  :aria-label="t('hosts.alias')"
                  :disable="busy"
                  @click="renaming = true"
                >
                  <q-tooltip>{{ t('hosts.alias') }}</q-tooltip>
                </q-btn>
              </div>
              <div class="origin">{{ current.url }}</div>
              <div class="host-state">
                <span :class="['dot', status(current)]" />
                <span>{{ t('hosts.' + status(current)) }}</span>
                <span v-if="current.builtin"> · {{ t('hosts.builtIn') }}</span>
              </div>
            </div>
          </div>
          <div v-if="caps" class="summary">
            <div v-for="item in loadItems" :key="item.key">
              <span>{{ t('hosts.' + item.key) }}</span>
              <strong><q-icon :name="item.icon" size="18px" />{{ caps[item.key] }}</strong>
            </div>
          </div>
          <div v-else class="offline-help text-warning" role="status">
            {{ t('hosts.offlineHint') }}
          </div>
          <q-btn
            v-if="!current.builtin"
            flat
            round
            dense
            icon="mdi-delete-outline"
            class="remove"
            :disable="busy || hasChanges || !canRemove"
            :aria-label="t('hosts.remove')"
            @click="openDialog('delete')"
          >
            <q-tooltip>{{ t(canRemove ? 'hosts.remove' : 'hosts.emptyFirst') }}</q-tooltip>
          </q-btn>
        </section>

        <section class="admin-card tasks">
          <div class="task-heading">
            <h2>{{ t('hosts.tasks') }}</h2>
            <p>{{ t('hosts.tasksHint') }}</p>
          </div>
          <div v-for="role in roles" :key="role" class="task" :data-role="role">
            <q-toggle
              :model-value="draft.roles"
              @update:model-value="setRoles"
              :val="role"
              dense
              left-label
              :aria-label="t('hosts.' + role)"
              :disable="busy || (!caps && !current.roles.includes(role))"
            >
              <span class="task-copy">
                <q-icon :name="roleIcons[role]" size="21px" />
                <span>
                  <strong>{{ t('hosts.' + role) }}</strong>
                  <span>{{ t('hosts.' + role + 'Hint') }}</span>
                </span>
              </span>
            </q-toggle>
            <div
              v-if="caps && draft.roles.includes(role) && !caps.roles.includes(role)"
              class="text-caption text-warning q-mt-sm"
            >
              {{ t('hosts.notReady') }}
            </div>
            <div
              v-if="draft.roles.includes(role) && (role === 'video' || role === 'gaming')"
              class="gpu-policy"
            >
              <q-select
                v-if="caps"
                outlined
                dense
                dark
                emit-value
                map-options
                v-model="draft[role + '_gpu']"
                :label="t('hosts.' + role + 'Gpu')"
                :options="choices(role)"
                :disable="busy"
                :error="choices(role).some((option) => option.disable)"
                hide-bottom-space
              />
              <q-input
                v-if="role === 'video'"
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
                :disable="busy"
                :error="!validLimit"
                :error-message="t('hosts.limitRange')"
              />
            </div>
            <section
              v-if="
                role === 'gaming' &&
                draft.roles.includes(role) &&
                (caps?.runtime === 'docker' || draft.steam_apparmor || draft.proton_apparmor)
              "
              class="valve-sandbox"
            >
              <strong>{{ t('hosts.valveProfile') }}</strong>
              <p class="text-caption q-mb-xs">
                {{ t(sandboxReady ? 'hosts.valveHint' : 'hosts.valveUnavailable') }}
              </p>
              <q-toggle
                v-for="key in ['steam_apparmor', 'proton_apparmor']"
                :key="key"
                v-model="draft[key]"
                :data-policy="key"
                :label="t('hosts.' + key)"
                :aria-label="t('hosts.' + key)"
                :disable="busy || (!sandboxReady && !draft[key])"
                dense
                left-label
              />
            </section>
            <q-expansion-item
              v-if="role === 'video' && draft.roles.includes(role)"
              :key="current.id"
              dark
              class="host-transcoding"
              :label="t('transcoding.policy')"
              :caption="profileSummary"
              :disable="busy"
            >
              <TranscodingOptions
                v-model="draft.transcoding"
                local
                :runtime="caps?.runtime"
                :defaults="defaults?.settings"
              />
            </q-expansion-item>
          </div>
          <div v-if="!draft.roles.length" class="notice">{{ t('hosts.drainHint') }}</div>
          <div
            v-if="dirty || renaming || issue === 'saveError' || issue === 'stale'"
            class="save-bar"
          >
            <p v-if="issue && !dialog && issue !== 'loadError'" role="alert" class="text-warning">
              {{ issue === 'invalid' ? t('transcoding.invalid') : t('hosts.' + issue) }}
            </p>
            <span v-else-if="dirty" role="status">{{ t('hosts.unsaved') }}</span>
            <q-btn
              v-if="issue === 'stale'"
              flat
              no-caps
              icon="mdi-undo-variant"
              :disable="busy"
              :label="t('hosts.reload')"
              @click="reloadPolicy"
            />
            <template v-else>
              <q-btn
                flat
                no-caps
                :label="t('common.cancel')"
                :disable="busy"
                @click="select(current)"
              />
              <q-btn
                unelevated
                color="primary"
                no-caps
                type="submit"
                :label="t('common.save')"
                :loading="action === 'save'"
                :disable="busy || !dirty || !valid"
              />
            </template>
          </div>
        </section>

        <RunnerGraphics v-if="caps" :key="current.id" :caps="caps" />
      </q-form>
      <RunnerInventory
        v-if="caps"
        :inert="busy || defaults?.hasChanges"
        :host="current.id"
        :gaming="current.roles.includes('gaming') || caps.games > 0"
        :key="current.id + ':' + inventoryVersion"
        @use-image="emit('use-image', $event)"
        @saved="updatedDefaults"
        @editing="editingDefaults = $event"
        @saving="savingDefaults = $event"
      />
    </template>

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
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import FloatingAddButton from 'src/shared/components/lists/FloatingAddButton.vue'
import { computed, onMounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import {
  listRunnerHosts,
  addRunnerHost,
  updateRunnerHost,
  removeRunnerHost,
} from 'src/features/admin/game-runtimes/gameRuntimesService'
import RunnerInventory from './RunnerInventory.vue'
import RunnerGraphics from './RunnerGraphics.vue'
import RunnerTranscodingDefaults from './RunnerTranscodingDefaults.vue'
import TranscodingOptions from './TranscodingOptions.vue'
import { formatSummary, hostTranscoding, validTuning } from './transcoding'
import { gpuChoices, useGpuRefresh } from 'src/features/setup/gpuChoices'
defineProps({ showDefaults: Boolean })
const emit = defineEmits(['use-image'])
const { t } = useI18n()
const $q = useQuasar()
const rows = ref([])
const current = ref(null)
const draft = ref(null)
const dialog = ref('')
const issue = ref('')
const action = ref('')
const defaults = ref(null)
const busy = computed(() => Boolean(action.value || defaults.value?.saving))
const inventoryVersion = ref(0)
const renaming = ref(false)
const editingDefaults = ref(false)
const savingDefaults = ref(false)
const registration = ref({})
const roleIcons = {
  files: 'mdi-folder-play-outline',
  analysis: 'mdi-magnify',
  video: 'mdi-movie-open-outline',
  gaming: 'mdi-gamepad-variant-outline',
}
const sandboxReady = computed(
  () =>
    caps.value?.runtime === 'docker' &&
    caps.value?.roles.includes('gaming') &&
    caps.value?.valve_apparmor === true,
)
const roles = Object.keys(roleIcons)
const loadItems = [
  { key: 'transcodes', icon: 'mdi-movie-play' },
  { key: 'analysis', icon: 'mdi-magnify' },
  { key: 'games', icon: 'mdi-controller' },
]
const caps = computed(() => current.value?.capabilities)
const validLimit = computed(
  () =>
    Number.isInteger(draft.value?.max_transcodes) &&
    draft.value.max_transcodes >= 0 &&
    draft.value.max_transcodes <= 64,
)
const valid = computed(() => validLimit.value && validTuning(draft.value.transcoding, true))
const profileSummary = computed(() => {
  const overrides = draft.value.transcoding
  const base = defaults.value?.settings
  if (!base) return t('transcoding.noDefaults')
  if (!base.enabled) return t('transcoding.off')
  const mode = t(Object.keys(overrides).length ? 'transcoding.custom' : 'transcoding.default')
  return mode + ' · ' + formatSummary(overrides, base, t('transcoding.none'))
})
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
    steam_apparmor: item.steam_apparmor === true,
    proton_apparmor: item.proton_apparmor === true,
    video_gpu,
    max_transcodes,
    transcoding: hostTranscoding(item.transcoding),
    revision,
  }
}
const dirty = computed(
  () =>
    current.value && JSON.stringify(policy(current.value)) !== JSON.stringify(policy(draft.value)),
)
const hasChanges = computed(() =>
  Boolean(dirty.value || editingDefaults.value || defaults.value?.hasChanges),
)
const saving = computed(() =>
  Boolean(
    (action.value && action.value !== 'load') || savingDefaults.value || defaults.value?.saving,
  ),
)
defineExpose({ hasChanges, saving })

function status(row) {
  if (!row.capabilities) return 'offline'
  return row.roles.length ? 'online' : 'drain'
}
function label(row) {
  return row.name || row.capabilities?.hostname || (row.builtin ? 'Coordinator' : row.url)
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
function setRoles(roles) {
  // A hidden invalid limit must not prevent disabling transcoding.
  if (!roles.includes('video')) {
    if (!validLimit.value) draft.value.max_transcodes = current.value.max_transcodes
    if (!validTuning(draft.value.transcoding, true)) {
      draft.value.transcoding = hostTranscoding(current.value.transcoding)
    }
  }
  draft.value.roles = roles
}
function switchHost(item) {
  if (!busy.value && !hasChanges.value && item.id !== current.value?.id) select(item)
}
function cancelRename() {
  draft.value.name = current.value.name
  renaming.value = false
}
function select(item) {
  renaming.value = false
  issue.value = ''
  current.value = item
  draft.value = item ? policy(item) : null
}
function updatedDefaults(settings) {
  if (caps.value && settings.hostname) caps.value.hostname = settings.hostname
  showSaved()
}
function showSaved() {
  $q?.notify?.({
    type: 'positive',
    message: t('common.saved'),
    position: 'top',
    classes: 'no-pointer-events',
    timeout: 1800,
  })
}
function openDialog(kind) {
  issue.value = ''
  dialog.value = kind
}
function close() {
  registration.value = {}
  dialog.value = ''
  issue.value = ''
}
async function load() {
  if (busy.value || hasChanges.value) return
  action.value = 'load'
  issue.value = ''
  defaults.value?.load()
  try {
    rows.value = await listRunnerHosts()
    inventoryVersion.value++
    select(rows.value.find((h) => h.id === current.value?.id) || rows.value[0])
  } catch {
    issue.value = 'loadError'
  } finally {
    action.value = ''
  }
}
function reloadPolicy() {
  select(current.value)
  return load()
}
async function save() {
  if (!valid.value || !dirty.value || busy.value || issue.value === 'stale') return
  action.value = 'save'
  issue.value = ''
  try {
    const updated = await updateRunnerHost(policy(draft.value))
    rows.value = rows.value.map((row) => (row.id === updated.id ? updated : row))
    select(updated)
    showSaved()
  } catch (e) {
    const status = e.response?.status
    issue.value = status === 409 ? 'stale' : status === 422 ? 'invalid' : 'saveError'
  } finally {
    action.value = ''
  }
}
async function submitDialog() {
  if (
    busy.value ||
    hasChanges.value ||
    !dialog.value ||
    (dialog.value === 'delete' && !canRemove.value)
  )
    return
  action.value = 'dialog'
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
    action.value = ''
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
usePageRefresh(load, 15000, {
  enabled: () => issue.value === 'loadError' && !busy.value && !hasChanges.value && !dialog.value,
})
</script>
<style scoped lang="scss">
.runner-pool {
  display: grid;
  grid-template-columns: minmax(0, 1.16fr) minmax(0, 1fr);
  gap: 16px;
  color: #f7f8fb;
  --muted: #a7acb6;
  --line: #ffffff17;
  --space: clamp(16px, 2vw, 23px);
  > * {
    grid-column: 1 / -1;
    min-width: 0;
  }
  .config-heading {
    margin-bottom: 4px;
  }
  :deep(.admin-card h2) {
    margin: 0;
    font-size: 18px;
    font-weight: 600;
    line-height: 1.35;
    letter-spacing: -0.01em;
  }
  :deep(.host-form p) {
    margin: 5px 0 0;
    color: var(--muted);
    font-size: 13px;
    line-height: 1.45;
  }
}
.empty {
  display: grid;
  justify-items: center;
  text-align: center;
  padding: 48px 20px;
  gap: 12px;
}
.runner-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(205px, 100%), 1fr));
  gap: 10px;
  max-height: 236px;
  overflow: auto;
  .q-item {
    min-width: 0;
    background: var(--admin-panel);
    border: 1px solid var(--line);
    border-radius: 12px;
    color: inherit;
    padding: 13px 15px;
    &.selected {
      background: rgba(57, 141, 244, 0.1);
      border-color: var(--q-primary);
    }
  }
  .q-item__section--side {
    padding-left: 6px;
  }
}
.host-origin,
.host-state,
.origin {
  color: var(--muted);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.host-state {
  margin-top: 5px;
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  font-size: 12px;
}
.dot {
  width: 7px;
  height: 7px;
  background: #eab75d;
  border-radius: 50%;
  margin-right: 2px;
  &.online {
    background: #52dba3;
  }
  &.offline {
    background: #f27b76;
  }
}
.host-form {
  display: contents;
}
.overview {
  grid-column: 1/-1;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  padding: 18px var(--space);
  position: relative;
}
.identity {
  display: flex;
  align-items: center;
  gap: 14px;
  flex: 1 1 246px;
  min-width: 0;
}
.host-icon {
  border-radius: 12px;
  width: 46px;
  height: 46px;
  background: #419fff1a;
  color: #72baff;
}
.host-name {
  min-width: 0;
  flex: 1;
  overflow-wrap: anywhere;
  .q-btn {
    color: var(--muted);
  }
}
.origin {
  margin-top: 2px;
}
.offline-help {
  font-size: 13px;
  flex: 1 1 220px;
}
.summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  text-align: center;
  > div {
    padding: 0 16px;
    color: var(--muted);
    font-size: 12px;
    & + div {
      border-left: 1px solid var(--line);
    }
  }
  strong {
    color: #f7f8fb;
    font-variant-numeric: tabular-nums;
    font-size: 18px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    margin-top: 4px;
  }
  .q-icon {
    color: var(--muted);
  }
}
.tasks {
  grid-column: 1;
  grid-row: span 2;
  align-self: start;
  min-width: 0;
  container: tasks / inline-size;
}
.task-heading {
  padding: var(--space);
}
.task {
  padding: 18px var(--space);
  border-top: 1px solid var(--line);
  .q-toggle {
    display: flex;
    justify-content: space-between;
    width: 100%;
    font-size: 36px;
  }
  :deep(.q-toggle__label) {
    padding-right: 14px;
    min-width: 0;
  }
}
.valve-sandbox {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
  .text-caption {
    color: var(--muted);
  }
  .q-toggle {
    min-height: 44px;
  }
  :deep(.q-toggle__label) {
    font-size: 14px;
  }
}
.task-copy {
  display: flex;
  gap: 12px;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.45;
  .q-icon {
    color: #bdc3cf;
    margin-top: 1px;
  }
  strong {
    display: block;
    font-size: 15px;
    font-weight: 550;
    color: #f7f8fb;
    margin-bottom: 3px;
  }
}
.gpu-policy {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 14px;
  margin: 14px 0 0 33px;
  .q-field {
    min-width: 0;
  }
  .q-select {
    flex: 1.45 1 210px;
  }
  .q-input {
    flex: 1 1 155px;
  }
  :deep(.q-field__native > span) {
    max-width: 100%;
    overflow-wrap: anywhere;
  }
}
.notice {
  font-size: 13px;
  color: #eab75d;
  padding: 0 var(--space) var(--space);
}
.host-transcoding {
  margin: 14px 0 0 33px;
  background: #ffffff06;
  border: 1px solid var(--line);
  border-radius: 10px;
  :deep(.q-item) {
    padding: 12px 14px;
  }
  :deep(.q-item__label--caption) {
    color: var(--muted);
    overflow-wrap: anywhere;
    line-height: 1.45 !important;
  }
  .transcode-options {
    padding: 14px;
    border-top: 1px solid var(--line);
  }
}
.runner-pool :deep(.save-bar) {
  position: sticky;
  bottom: 0;
  z-index: 1;
  background: var(--admin-panel);
  border-top: 1px solid var(--line);
  border-radius: 0 0 15px 15px;
  padding: 12px var(--space);
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  span,
  p {
    flex: 1 1 160px;
    font-size: 13px;
    color: var(--muted);
    margin: 0;
  }
}
.host-form > .devices,
.runner-pool > .inventory {
  grid-column: 2;
  min-width: 0;
}
.single .tasks {
  grid-column: 1/-1;
}
.dialog {
  width: 465px;
  max-width: 95vw;
}
@container admin-config (max-width: 870px) {
  .runner-pool {
    grid-template-columns: minmax(0, 1fr);
  }
  .host-form > .devices,
  .runner-pool > .inventory {
    grid-column: 1;
  }
  .tasks {
    grid-row: auto;
  }
}
@container admin-config (max-width: 690px) {
  .summary {
    width: 100%;
    border-top: 1px solid var(--line);
    padding-top: 12px;
    > div {
      padding: 0 3px;
      overflow-wrap: anywhere;
    }
  }
  .identity {
    padding-right: 24px;
  }
  .remove {
    position: absolute;
    top: 12px;
    right: 12px;
  }
}
@container tasks (max-width: 460px) {
  .gpu-policy,
  .host-transcoding {
    margin-left: 0;
  }
}
@container admin-config (max-width: 350px) {
  .host-icon {
    display: none;
  }
  .identity {
    flex-basis: 100%;
  }
  .summary > div {
    font-size: 11px;
  }
}
</style>
