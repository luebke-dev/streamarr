<template>
  <section class="vpn" aria-label="WireGuard">
    <header>
      <q-icon name="mdi-shield-outline" size="19px" />
      <span>WireGuard</span>
      <q-toggle
        v-if="status"
        v-model="enabled"
        aria-label="WireGuard"
        :disable="disabled"
        class="q-ml-auto"
      />
    </header>
    <div v-if="!status" class="actions">
      <span role="status">{{ label(tunnel.reading ? 'checking' : 'loadFailed') }}</span>
    </div>
    <template v-else>
      <p>{{ label('scope') }}</p>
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
          :disable="disabled"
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
          :disable="disabled"
          :label="label('remove')"
          @update:model-value="confirmed = false"
        />
        <q-checkbox
          v-if="needsConfirmation"
          v-model="confirmed"
          dense
          class="warning"
          :disable="disabled"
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

const props = defineProps({
  tunnel: { type: Object, required: true },
  disabled: Boolean,
})
const { t } = useI18n()
const label = (name) => t('adminDownloaders.wireguard.' + name)
const maxSize = 16 * 1024
const status = computed(() => props.tunnel.status)
const file = ref(null)
const choice = ref(null)
const remove = ref(false)
const confirmed = ref(false)
const error = ref('')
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
    (!needsConfirmation.value || confirmed.value) &&
    (!enabled.value || !!file.value || status.value.configured) &&
    error.value !== 'invalid_profile',
)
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
.actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 12px;
}
</style>
