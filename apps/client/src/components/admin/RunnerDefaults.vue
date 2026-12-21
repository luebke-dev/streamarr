<template>
  <q-expansion-item
    dark
    icon="mdi-tune"
    :label="t('runner.settings')"
    :caption="t(settings.turn_server ? 'runner.customRelay' : 'runner.noRelay')"
    expand-separator
  >
    <q-form class="runner-form q-px-md q-pb-md" @submit.prevent="save">
      <p v-if="settings.revision === 0" class="q-mt-sm">{{ t('runner.initialValues') }}</p>
      <section>
        <h3>{{ t('runner.network') }}</h3>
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
      <section>
        <h3>{{ t('runner.sessionLimits') }}</h3>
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
      </section>
      <section>
        <h3>{{ t('runner.hostDefaults') }}</h3>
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
      <div v-if="problem || issue" role="alert" class="text-amber q-pb-md">
        {{ t('runner.' + (problem || issue)) }}
      </div>
      <div class="row justify-end items-center q-gutter-sm">
        <q-btn
          v-if="issue === 'stale'"
          no-caps
          flat
          icon="mdi-refresh"
          :label="t('runner.refresh')"
          @click="emit('refresh')"
        />
        <q-btn
          v-else
          no-caps
          flat
          :disable="busy || !dirty"
          :label="t('common.reset')"
          @click="reset"
        />
        <q-btn
          unelevated
          no-caps
          color="primary"
          icon="mdi-content-save-outline"
          type="submit"
          :loading="busy"
          :disable="!canSave"
          :label="t('common.save')"
        />
      </div>
    </q-form>
  </q-expansion-item>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { saveRunnerSettings } from 'src/services/gameRuntimesService'

const props = defineProps({
  host: { type: String, default: 'default' },
  settings: { type: Object, required: true },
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
const emit = defineEmits(['saved', 'refresh'])
const { t } = useI18n()
const $q = useQuasar()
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
    emit('saved', updated)
    $q?.notify?.({ type: 'positive', message: t('common.saved') })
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
.runner-form {
  max-width: 930px;
}
.runner-form section {
  padding: 20px 0;
  border-top: 1px solid #ffffff15;
}
h3 {
  font-size: 16px;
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
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
  gap: 16px;
}
.wide {
  grid-column: 1/-1;
  margin-bottom: 0;
}
</style>
