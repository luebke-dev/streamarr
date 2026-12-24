<template>
  <div class="vpn-details">
    <dl v-if="connected || status.endpoint" class="vpn-metrics">
      <div v-if="connected">
        <dt>
          {{ label('exitIp') }}
          <q-icon name="mdi-information-outline" size="14px" :aria-label="label('ipService')">
            <q-tooltip>{{ label('ipService') }}</q-tooltip>
          </q-icon>
        </dt>
        <dd class="exit-ip" :aria-busy="status.checking_exit">
          {{ status.exit_ip || label(status.checking_exit ? 'checking' : 'checkFailed') }}
        </dd>
      </div>
      <div v-if="status.endpoint">
        <dt>{{ label('endpoint') }}</dt>
        <dd>{{ status.endpoint }}</dd>
      </div>
      <div>
        <dt>{{ label('handshake') }}</dt>
        <dd>{{ handshake }}</dd>
      </div>
      <div>
        <dt>{{ label('traffic') }}</dt>
        <dd>
          {{ formatFileSize(status.received_bytes) }} / {{ formatFileSize(status.sent_bytes) }}
        </dd>
      </div>
    </dl>
    <p v-if="!connected" class="text-warning">{{ label('waiting') }}</p>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'

const props = defineProps({ status: { type: Object, required: true } })
const { t, locale } = useI18n()
const label = (name) => t('adminDownloaders.wireguard.' + name)
const status = computed(() => props.status)
const connected = computed(() => status.value.state === 'connected')
const handshake = computed(() => {
  const value = status.value.last_handshake_at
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
</script>

<style scoped lang="scss">
.vpn-details {
  margin-top: 16px;
  font-size: 13px;
  line-height: 1.5;
  p {
    margin: 0;
  }
}
.vpn-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 16px;
  margin: 0;
  & + p {
    margin-top: 12px;
  }
  dt {
    font-size: 12px;
    color: #a7acb6;
  }
  dd {
    font-variant-numeric: tabular-nums;
    color: #f3f5f7;
    overflow-wrap: anywhere;
    margin: 2px 0 0;
  }
}
@container services (min-width: 760px) {
  .vpn-metrics {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
</style>
