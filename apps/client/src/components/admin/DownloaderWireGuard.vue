<template>
  <section class="vpn" :aria-label="'WireGuard · ' + service.label">
    <button class="summary" type="button" :aria-expanded="expanded" @click="toggle">
      <q-icon :name="connected ? 'mdi-shield-check-outline' : 'mdi-shield-outline'" size="18px" />
      <span>WireGuard</span>
      <span class="state" :class="{ connected, waiting: status?.enabled && !connected }">
        {{ label(status?.state || (reading ? 'checking' : 'unavailable')) }}
      </span>
      <q-icon :name="expanded ? 'mdi-chevron-up' : 'mdi-chevron-down'" size="19px" />
    </button>
    <div v-if="expanded" class="details">
      <div v-if="!status" class="actions">
        <span>{{ label(reading ? 'checking' : 'loadFailed') }}</span>
        <q-btn
          flat
          no-caps
          icon="mdi-refresh"
          :label="t('setupGuide.recheck')"
          :loading="reading"
          @click="refresh"
        />
      </div>
      <template v-else>
        <p v-if="status.enabled" :class="{ warning: !connected }" role="status">
          {{ label(connected ? 'protected' : 'waiting') }}
        </p>
        <p v-else>{{ label('scope') }}</p>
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
        <div v-if="connected" class="actions exit">
          <q-btn
            flat
            no-caps
            dense
            icon="mdi-earth"
            :label="label('checkIp')"
            :disable="busy"
            :loading="action === 'check'"
            @click="check"
          />
          <span>{{ exit || label('ipService') }}</span>
        </div>
        <div v-if="confirm" class="confirm" role="alert">
          <p>{{ label(confirm === 'remove' ? 'confirmRemove' : 'confirmDisable') }}</p>
          <div class="actions">
            <q-btn no-caps flat :label="t('common.cancel')" :disable="busy" @click="confirm = ''" />
            <q-btn
              no-caps
              unelevated
              color="negative"
              :label="label(confirm)"
              :loading="busy"
              @click="save(false)"
            />
          </div>
        </div>
        <template v-else>
          <div v-if="importing" class="import">
            <p>{{ label('hint') }}</p>
            <q-file
              dark
              outlined
              dense
              clearable
              :model-value="file"
              :label="label('file')"
              accept=".conf,text/plain,application/octet-stream"
              :max-file-size="maxSize"
              :disable="busy"
              @update:model-value="select"
              @rejected="reject"
            >
              <template #prepend><q-icon name="mdi-file-key-outline" /></template>
            </q-file>
          </div>
          <div class="actions">
            <q-btn
              v-if="importing || !status.enabled"
              color="primary"
              no-caps
              unelevated
              :disable="busy || (importing && !file)"
              :loading="action === 'save'"
              :label="label(importing ? 'import' : 'enable')"
              @click="save(true)"
            />
            <q-btn
              v-if="status.configured || status.enabled"
              flat
              no-caps
              :disable="busy"
              :label="replace ? t('common.cancel') : label('replace')"
              @click="edit"
            />
            <q-btn
              v-if="status.enabled && !replace"
              flat
              no-caps
              :disable="busy"
              :label="label('disable')"
              @click="confirm = 'disable'"
            />
            <q-btn
              v-if="status.configured && !replace"
              flat
              no-caps
              color="red-4"
              :disable="busy"
              :label="label('remove')"
              @click="confirm = 'remove'"
            />
          </div>
        </template>
      </template>
      <p v-if="error" class="warning" role="alert">{{ label(error) }}</p>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useInterval } from 'src/composables/useInterval'
import { formatFileSize } from 'src/composables/useMediaFormatters'
import {
  getDownloaderWireGuard,
  saveDownloaderWireGuard,
  checkDownloaderExit,
} from 'src/services/acquisitionAdminService'

const props = defineProps({ service: { type: Object, required: true } })
const { t, locale } = useI18n()
const label = (name) => t('adminDownloaders.wireguard.' + name)
const maxSize = 16 * 1024
const status = ref(null)
const expanded = ref(false)
const reading = ref(false)
const file = ref(null)
const replace = ref(false)
const confirm = ref('')
const error = ref('')
const action = ref('')
const exit = ref('')
const busy = computed(() => !!action.value)
const importing = computed(() => replace.value || !status.value?.configured)
const connected = computed(() => status.value?.state === 'connected')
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
let revision = 0

async function refresh() {
  if (reading.value || busy.value) return
  const id = ++revision
  reading.value = true
  try {
    const current = await getDownloaderWireGuard(props.service.profile)
    if (revision !== id) return
    if (current.endpoint !== status.value?.endpoint || current.state !== 'connected')
      exit.value = ''
    status.value = current
  } catch {
    if (revision === id) {
      status.value = null
      exit.value = ''
      confirm.value = ''
    }
  } finally {
    reading.value = false
  }
}
watch(() => props.service, refresh, { immediate: true })
useInterval(
  () => {
    if (!document.hidden && (expanded.value || status.value?.enabled)) refresh()
  },
  5000,
  { immediate: true },
)

function reset() {
  file.value = null
  replace.value = false
  confirm.value = ''
  error.value = ''
  exit.value = ''
}
function toggle() {
  if (busy.value) return
  expanded.value = !expanded.value
  reset()
  if (expanded.value) refresh()
}
function edit() {
  const next = !replace.value
  reset()
  replace.value = next
}
function reject() {
  file.value = null
  error.value = 'invalid_profile'
}
function select(value) {
  file.value = value
  error.value = ''
}
async function check() {
  if (busy.value || !connected.value) return
  revision++
  action.value = 'check'
  error.value = ''
  exit.value = ''
  try {
    exit.value = await checkDownloaderExit(props.service.profile)
  } catch {
    error.value = 'checkFailed'
  } finally {
    action.value = ''
  }
}
async function save(enabled) {
  if (busy.value || (!enabled && !confirm.value)) return
  const payload = { enabled }
  if (!enabled) {
    payload.confirm_direct = true
    payload.remove = confirm.value === 'remove'
  }
  revision++
  error.value = ''
  action.value = 'save'
  try {
    if (enabled && importing.value) {
      const picked = file.value
      if (!picked || !picked.size || picked.size > maxSize) return reject()
      payload.profile = await picked.text()
    }
    status.value = await saveDownloaderWireGuard(props.service.profile, payload)
    reset()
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
  } finally {
    action.value = ''
    if (error.value === 'saveFailed') refresh()
  }
}
</script>
<style scoped lang="scss">
.vpn {
  margin: 0 var(--inset) 14px;
  color: #b8bdc6;
  background: #ffffff06;
  border: 1px solid var(--admin-line, #ffffff15);
  border-radius: 10px;
  overflow-wrap: anywhere;
}
.summary {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 10px 12px;
  border: 0;
  border-radius: inherit;
  background: transparent;
  cursor: pointer;
  font: inherit;
  font-weight: 500;
  color: #edf0f5;
  text-align: left;
  min-height: 44px;
  &:hover {
    background: #ffffff07;
  }
  &:focus-visible {
    outline: 2px solid #82bfff;
  }
  .state {
    margin-left: auto;
    font-size: 13px;
    font-weight: 400;
    color: #b8bdc6;
    text-align: right;
  }
  .connected {
    color: #59ddb2;
  }
  .waiting {
    color: #ffcb75;
  }
}
.details {
  display: grid;
  padding: 4px 12px 14px;
  gap: 14px;
  grid-template-columns: minmax(0, 1fr);
  p {
    margin: 0;
    font-size: 13px;
    line-height: 1.55;
  }
  .warning {
    color: #ffcb75;
  }
}
.import,
.confirm {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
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
  gap: 6px;
  :deep(.q-btn) {
    max-width: 100%;
  }
}
.exit {
  gap: 5px 12px;
  color: #a9cfff;
  span {
    font-size: 12px;
    color: #b8bdc6;
  }
}
</style>
