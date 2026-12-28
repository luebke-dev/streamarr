<template>
  <q-item
    v-for="group in sections"
    :key="group.key"
    clickable
    :data-section="group.key"
    @click="section = group.key"
  >
    <q-item-section avatar><q-icon :name="group.icon" /></q-item-section>
    <q-item-section>
      <q-item-label>{{ t('runner.' + group.key) }}</q-item-label>
      <q-item-label caption>{{ group.summary }}</q-item-label>
    </q-item-section>
    <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
  </q-item>
  <q-dialog :model-value="Boolean(section)" :persistent="busy || dirty" @hide="close">
    <q-card class="runner-dialog" dark>
      <q-form class="runner-form" @submit.prevent="save">
        <q-card-section v-if="section">
          <h2>{{ t('runner.' + section) }}</h2>
          <p v-if="settings.revision === 0" class="q-mt-sm">{{ t('runner.initialValues') }}</p>

          <section v-if="section === 'network'">
            <p>{{ t('runner.networkHelp') }}</p>
            <q-input
              outlined
              dense
              dark
              :disable="busy"
              maxlength="320"
              v-model.trim="form.stun_server"
              label="STUN"
              placeholder="stun:stun.example.org:3478"
            />
            <q-toggle
              dark
              dense
              :disable="busy"
              v-model="relay"
              class="q-mt-md"
              :label="t('runner.ownRelay')"
            />
            <div v-if="relay" class="fields q-mt-md">
              <q-input
                outlined
                dense
                dark
                :disable="busy"
                class="wide"
                maxlength="320"
                v-model.trim="form.turn_server"
                :label="t('runner.relayHost')"
                placeholder="turn:relay.example.org:3478"
              />
              <q-input
                outlined
                dense
                dark
                :disable="busy"
                maxlength="256"
                v-model.trim="form.turn_username"
                autocomplete="off"
                :label="t('runner.relayUser')"
              />
              <q-input
                outlined
                dense
                dark
                :disable="busy"
                maxlength="1024"
                v-model="password"
                type="password"
                autocomplete="new-password"
                :label="t('runner.relayPass')"
                :placeholder="sameRelay ? t('runner.retained') : ''"
              />
              <p class="wide">{{ t('runner.credentialHelp') }}</p>
            </div>
            <p v-else-if="settings.turn_server" class="text-amber q-mt-sm">
              {{ t('runner.clearsRelay') }}
            </p>
          </section>
          <section v-if="section === 'sessionLimits'">
            <p>{{ t('runner.limitHelp') }}</p>
            <div class="fields">
              <q-input
                v-for="[key, label, min, max] in limits"
                :key="key"
                outlined
                dense
                dark
                :disable="busy"
                v-model.number="form[key]"
                type="number"
                step="1"
                :min="min"
                :max="max"
                :label="t('runner.' + label)"
                :suffix="key.endsWith('_secs') ? 's' : ''"
              />
            </div>
            <q-separator class="q-my-lg" />
            <div class="text-subtitle1 q-mb-sm">{{ t('adminOverlays.badges.live_preview') }}</div>
            <p>{{ t('runner.previewHelp') }}</p>
            <div class="fields">
              <q-select
                v-model="form.preview_encoders"
                :options="[0, 1, 2, 3, 4]"
                :disable="busy"
                :label="t('runner.previewSlots')"
                dark
                dense
                outlined
              />
              <q-toggle
                v-model="form.preview_hardware_only"
                :disable="busy || !form.preview_encoders"
                :label="t('runner.previewHardware')"
                dark
                dense
              />
            </div>
          </section>
          <section v-if="section === 'hostDefaults'">
            <p>{{ t('runner.hostHelp') }}</p>
            <div class="fields">
              <q-input
                v-if="typeof form.hostname === 'string'"
                v-model.trim="form.hostname"
                class="wide"
                outlined
                dense
                dark
                required
                maxlength="80"
                :disable="busy"
                :label="t('runner.hostname')"
              />
              <q-input
                outlined
                dense
                dark
                :disable="busy"
                maxlength="255"
                v-model.trim="form.gow_image"
                :label="t('runner.steamImage')"
              />
              <q-select
                outlined
                dense
                dark
                :disable="busy"
                v-model="form.gow_compositor"
                :options="['gamescope', 'sway']"
                :label="t('runner.compositor')"
              />
            </div>
            <div v-if="typeof form.dump_container_logs === 'boolean'" class="q-mt-md">
              <q-toggle
                dark
                dense
                v-model="form.dump_container_logs"
                :disable="busy"
                :label="t('runner.includeLogs')"
              />
              <p>{{ t('runner.logHint') }}</p>
            </div>
            <div v-if="typeof form.prefer_vulkan === 'boolean'" class="q-mt-sm">
              <q-toggle
                v-model="form.prefer_vulkan"
                :disable="busy"
                :label="t('runner.vulkan')"
                color="primary"
                dense
              />
              <p class="q-mt-sm">
                {{ t('runner.vulkanHelp') }}
                {{
                  codecs.length
                    ? t('runner.vulkanFound', { codecs: codecs.join(', ') })
                    : t('runner.vulkanUnavailable')
                }}
              </p>
            </div>
          </section>
          <div v-if="problem || issue" role="alert" class="text-warning q-pt-md">
            {{ t('runner.' + (problem || issue)) }}
          </div>
        </q-card-section>
        <q-card-actions align="right" class="actions">
          <q-btn flat no-caps :disable="busy" :label="t('common.cancel')" @click="close" />
          <q-btn
            v-if="issue === 'stale'"
            no-caps
            flat
            icon="mdi-undo-variant"
            :label="t('hosts.reload')"
            @click="emit('refresh')"
          />
          <q-btn
            v-else
            unelevated
            no-caps
            color="primary"
            icon="mdi-content-save-outline"
            type="submit"
            :loading="busy"
            :disable="!canSave"
            :label="t('common.save')"
          />
        </q-card-actions>
      </q-form>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { saveRunnerSettings } from 'src/features/admin/game-runtimes/gameRuntimesService'

const props = defineProps({
  host: { type: String, default: 'default' },
  settings: { type: Object, required: true },
  runtime: { type: String, default: '' },
  vulkanEncoders: { type: Array, default: () => [] },
})
const codecs = computed(() =>
  [
    ['vulkanh264', 'H.264'],
    ['vulkanh265', 'HEVC'],
    ['vulkanav1', 'AV1'],
  ]
    .filter(([prefix]) => props.vulkanEncoders.some((name) => name.startsWith(prefix)))
    .map(([, label]) => label),
)
const emit = defineEmits(['saved', 'refresh', 'editing', 'saving'])
const { t } = useI18n()
const section = ref('')
const sections = computed(() => {
  const s = props.settings
  const secs = s.reconnect_grace_secs
  return [
    {
      key: 'network',
      icon: 'mdi-lan-connect',
      summary: t(s.turn_server ? 'runner.customRelay' : 'runner.noRelay'),
    },
    {
      key: 'sessionLimits',
      icon: 'mdi-timer-outline',
      summary: t('runner.sessionSummary', {
        total: s.max_sessions_global || '∞',
        perUser: s.max_sessions_per_user || '∞',
        wait: secs && secs % 60 === 0 ? secs / 60 + ' min' : secs + ' s',
      }),
    },
    {
      key: 'hostDefaults',
      icon: 'mdi-controller',
      summary: [s.hostname, props.runtime, s.gow_compositor].filter(Boolean).join(' · '),
    },
  ]
})
const form = ref({})
const relay = ref(false)
const password = ref('')
const busy = ref(false)
const issue = ref('')
const limits = [
  ['max_sessions_global', 'sessions', 0, 65535],
  ['max_sessions_per_user', 'user', 0, 65535],
  ['reconnect_grace_secs', 'rejoin', 0, 3600],
  ['twitch_grace_secs', 'broadcast', 0, 3600],
  ['session_timeout_secs', 'timeout', 0, 86400],
  ['ws_ticket_ttl_secs', 'ticket', 10, 600],
]

function close() {
  if (busy.value) return
  section.value = ''
  reset()
}
function reset() {
  form.value = { ...props.settings }
  delete form.value.turn_password_set
  for (const key of ['prefer_vulkan', 'hostname', 'dump_container_logs']) {
    if (form.value[key] == null) delete form.value[key]
  }
  password.value = ''
  issue.value = ''
  relay.value = Boolean(props.settings.turn_server)
}
watch(() => props.settings, reset, { immediate: true })

const sameRelay = computed(
  () =>
    props.settings.turn_password_set &&
    form.value.turn_server === props.settings.turn_server &&
    form.value.turn_username === props.settings.turn_username,
)
const body = computed(() => ({
  ...form.value,
  turn_server: relay.value ? form.value.turn_server : '',
  turn_username: relay.value ? form.value.turn_username : '',
  ...(relay.value && password.value ? { turn_password: password.value } : {}),
}))
const dirty = computed(
  () =>
    relay.value !== Boolean(props.settings.turn_server) ||
    Object.entries(body.value).some(([k, v]) => v !== props.settings[k]),
)
watch(dirty, (value) => emit('editing', value))
watch(busy, (value) => emit('saving', value))

const problem = computed(() => {
  const v = body.value
  if (relay.value && !v.turn_server) return 'requiredRelay'
  if (relay.value && !sameRelay.value && Boolean(v.turn_username) !== Boolean(password.value))
    return 'credentialPair'
  if (v.hostname !== undefined && !v.hostname.trim()) return 'nameRequired'
  if (!v.gow_image) return 'imageRequired'
  if (limits.some(([k, , min, max]) => !Number.isInteger(v[k]) || v[k] < min || v[k] > max))
    return 'range'
  if (
    v.twitch_grace_secs > v.reconnect_grace_secs ||
    (v.session_timeout_secs > 0 && v.session_timeout_secs < v.reconnect_grace_secs)
  )
    return 'order'
  return ''
})

const canSave = computed(
  () =>
    (dirty.value || props.settings.revision === 0) &&
    !problem.value &&
    !busy.value &&
    issue.value !== 'stale',
)

async function save() {
  if (!canSave.value) return
  busy.value = true
  issue.value = ''
  try {
    const updated = await saveRunnerSettings(body.value, props.host)
    password.value = ''
    section.value = ''
    emit('saved', updated)
  } catch (error) {
    const status = error.response?.status
    issue.value = { 409: 'stale', 422: 'checkValues' }[status] || 'saveError'
    if (status === 409) password.value = ''
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.runner-dialog {
  width: 690px;
  max-width: 95vw;
}
.runner-form > .q-card__section {
  padding: clamp(16px, 3vw, 24px);
}
.actions {
  position: sticky;
  bottom: 0;
  z-index: 1;
  background-color: var(--q-dark);
  padding: 12px 16px;
  border-top: 1px solid #ffffff15;
}
h2 {
  font-size: 20px;
  line-height: 1.35;
  font-weight: 600;
  letter-spacing: normal;
  margin: 0 0 6px;
}
p {
  color: #b4bac4;
  font-size: 13px;
  margin: 0 0 15px;
  max-width: 85ch;
  line-height: 1.5;
}
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 270px), 1fr));
  gap: 16px;
}
.wide {
  grid-column: 1/-1;
  margin-bottom: 0;
}
</style>
