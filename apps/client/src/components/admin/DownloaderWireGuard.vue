<template>
  <section class="vpn" aria-label="WireGuard">
    <header>
      <q-icon name="mdi-shield-outline" size="19px" />
      <span>WireGuard</span>
      <q-toggle
        v-if="status"
        v-model="enabled"
        aria-label="WireGuard"
        :disable="busy"
        class="q-ml-auto"
      />
    </header>
    <div v-if="!status" class="actions">
      <span role="status">{{ label(tunnel.reading ? 'checking' : 'loadFailed') }}</span>
      <q-btn
        flat
        dense
        no-caps
        icon="mdi-refresh"
        :label="t('setupGuide.recheck')"
        :loading="tunnel.reading"
        :disable="busy"
        @click="tunnel.refresh"
      />
    </div>
    <template v-else>
      <p v-if="!changed" :class="{ warning: status.enabled && !connected }" role="status">
        {{ label(!status.enabled ? 'scope' : connected ? 'protected' : 'waiting') }}
      </p>
      <dl v-if="status.endpoint" class="stats">
        <div>
          <dt>{{ label('endpoint') }}</dt>
          <dd>{{ status.endpoint }}</dd>
        </div>
        <div v-if="status.enabled">
          <dt>{{ label('handshake') }}</dt>
          <dd>{{ handshake }}</dd>
        </div>
        <div v-if="status.enabled">
          <dt>{{ label('traffic') }}</dt>
          <dd>
            {{ formatFileSize(status.received_bytes) }} / {{ formatFileSize(status.sent_bytes) }}
          </dd>
        </div>
      </dl>
      <div v-if="connected && !changed" class="actions exit">
        <q-btn
          flat
          no-caps
          dense
          icon="mdi-earth"
          :label="label('checkIp')"
          :disable="busy"
          :loading="checking"
          @click="check"
        />
        <span>{{ exit || label('ipService') }}</span>
      </div>
      <template v-if="enabled">
        <q-file
          dark
          outlined
          dense
          clearable
          :model-value="file"
          :label="label(status.configured ? 'replace' : 'file')"
          accept=".conf,text/plain,application/octet-stream"
          :max-file-size="maxSize"
          :disable="busy"
          @update:model-value="select"
          @rejected="reject"
        >
          <template #prepend><q-icon name="mdi-file-key-outline" /></template>
        </q-file>
        <p>{{ label(status.configured && !file ? 'keep' : 'hint') }}</p>
      </template>
      <template v-else>
        <q-checkbox
          v-if="status.configured"
          v-model="remove"
          dense
          :disable="busy"
          :label="label('remove')"
          @update:model-value="confirmed = false"
        />
        <q-checkbox
          v-if="needsConfirmation"
          v-model="confirmed"
          dense
          class="warning"
          :disable="busy"
          :label="label(remove ? 'confirmRemove' : 'confirmDisable')"
        />
      </template>
    </template>
    <p v-if="error" class="warning" role="alert">{{ label(error) }}</p>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatFileSize } from 'src/composables/useMediaFormatters'
import { checkDownloaderExit } from 'src/services/acquisitionAdminService'

const props = defineProps({
  tunnel: { type: Object, required: true },
  disabled: Boolean,
})
const { t, locale } = useI18n()
const label = (name) => t('adminDownloaders.wireguard.' + name)
const maxSize = 16 * 1024
const status = computed(() => props.tunnel.status)
const connected = computed(() => status.value?.state === 'connected')
const checking = ref(false)
const busy = computed(() => props.disabled || checking.value)
const file = ref(null)
const choice = ref(null)
const remove = ref(false)
const confirmed = ref(false)
const error = ref('')
const exit = ref('')
const enabled = computed({
  get: () => choice.value ?? status.value?.enabled ?? false,
  set(value) {
    reset()
    choice.value = value
  },
})
const needsConfirmation = computed(() => !enabled.value && (status.value?.enabled || remove.value))
const changed = computed(
  () =>
    !!file.value ||
    remove.value ||
    (choice.value !== null && choice.value !== status.value?.enabled),
)
const ready = computed(
  () =>
    !!status.value &&
    !checking.value &&
    (!needsConfirmation.value || confirmed.value) &&
    (!enabled.value || !!file.value || status.value.configured) &&
    error.value !== 'invalid_profile',
)
const handshake = computed(() => {
  const value = status.value?.last_handshake_at
  return value
    ? new Date(value * 1000).toLocaleString(locale.value, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
    : '–'
})
watch([connected, () => status.value?.endpoint], () => {
  exit.value = ''
})
watch(
  () => status.value?.enabled,
  () => {
    confirmed.value = false
  },
)

function reset() {
  file.value = null
  choice.value = null
  remove.value = false
  confirmed.value = false
  error.value = ''
  exit.value = ''
}
function reject() {
  file.value = null
  error.value = 'invalid_profile'
}
function select(value) {
  file.value = value
  if (value) choice.value = true
  error.value = ''
}
async function check() {
  if (busy.value || !connected.value || changed.value) return
  const endpoint = status.value.endpoint
  checking.value = true
  error.value = ''
  exit.value = ''
  try {
    const ip = await checkDownloaderExit(props.tunnel.profile)
    if (connected.value && status.value.endpoint === endpoint) exit.value = ip
  } catch {
    error.value = 'checkFailed'
  } finally {
    checking.value = false
  }
}

// Called only by the downloader form. The key never enters the client record.
async function apply() {
  if (!ready.value || !changed.value) return false
  error.value = ''
  const payload = { enabled: enabled.value }
  if (needsConfirmation.value) {
    payload.confirm_direct = true
    payload.remove = remove.value
  }
  try {
    if (file.value) {
      if (!file.value.size || file.value.size > maxSize) {
        reject()
        return false
      }
      payload.profile = await file.value.text()
    }
    await props.tunnel.apply(payload)
    reset()
    return true
  } catch (reason) {
    const code = reason.response?.data?.detail
    const known = [
      'busy',
      'duplicate_device',
      'endpoint_ip',
      'full_tunnel',
      'invalid_dns',
      'invalid_mtu',
      'unsupported_option',
      'single_peer',
      'invalid_key',
      'invalid_address',
      'invalid_profile',
      'profile_required',
      'unreadable_profile',
      'confirm_direct',
    ]
    error.value = known.includes(code) ? code : 'saveFailed'
    if (error.value === 'saveFailed') {
      confirmed.value = false
      await props.tunnel.refresh()
    }
    return false
  }
}
defineExpose({ ready, changed, needsConfirmation, apply })
</script>
<style scoped lang="scss">
.vpn {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  border-top: 1px solid #ffffff20;
  padding-top: 10px;
  color: #b8bdc6;
  gap: 12px;
  font-size: 13px;
  line-height: 1.5;
  p {
    margin: 0;
  }
  header {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 15px;
    font-weight: 550;
    color: #f3f5f7;
  }
  .warning {
    color: #ffcb75;
  }
  :deep(.q-checkbox) {
    align-items: flex-start;
  }
}
.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(158px, 100%), 1fr));
  gap: 10px;
  margin: 0;
  dt {
    font-size: 12px;
  }
  dd {
    color: #f3f5f7;
    margin: 2px 0 0;
    font-variant-numeric: tabular-nums;
  }
}
.actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 12px;
}
.exit {
  color: #a9cfff;
  span {
    font-size: 12px;
    color: #b8bdc6;
  }
}
</style>
