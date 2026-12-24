<template>
  <section class="admin-card devices">
    <h2>{{ t('hosts.devices') }}</h2>
    <p>{{ t(caps.devices.length ? 'hosts.autoHint' : 'hosts.noGpu') }}</p>

    <details v-for="gpu in caps.devices" :key="gpu.id" class="device">
      <summary>
        <q-icon name="mdi-expansion-card" size="22px" />
        <span>
          <strong>{{ gpuLabel(caps.devices, gpu) }}</strong>
          <span class="spec">
            <span v-if="gpu.memory">{{ (gpu.memory / 1024).toFixed(1) }} GiB</span>
            <span v-if="gpu.encoder">{{ gpu.encoder.toUpperCase() }}</span>
            <span v-if="!gpu.probing">{{ t('hosts.codecs') }}</span>
            <span v-else role="status"
              ><q-spinner size="12px" /> {{ t('setupGuide.probing') }}</span
            >
          </span>
        </span>
        <q-icon class="chevron" name="mdi-chevron-down" size="21px" />
      </summary>
      <p>{{ gpu.roles.map((k) => t('hosts.' + k)).join(' · ') || t('hosts.noTasks') }}</p>
      <GpuCodecs :device="gpu" />
    </details>

    <div v-if="caps.roles.includes('video')" class="ffmpeg">
      <q-icon name="mdi-movie-open-outline" size="17px" />
      {{ t(caps.runtime === 'kubernetes' ? 'hosts.ffmpegJobs' : 'hosts.ffmpegContainers') }}
    </div>
  </section>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import GpuCodecs from 'src/shared/components/GpuCodecs.vue'
import { gpuLabel } from 'src/features/setup/gpuChoices'
defineProps({ caps: { type: Object, required: true } })
const { t } = useI18n()
</script>

<style scoped lang="scss">
.devices {
  padding: var(--space) var(--space) 0;
  > p {
    padding-bottom: 14px;
  }
}
.device {
  border-top: 1px solid var(--line);
  overflow-wrap: anywhere;
  summary {
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 15px 0;
    list-style: none;
    &::-webkit-details-marker {
      display: none;
    }
    &:hover strong,
    &:focus-visible strong {
      color: #89c5ff;
    }
    .q-icon {
      color: var(--muted);
    }
    strong {
      font-weight: 550;
    }
  }
  .chevron {
    margin-left: auto;
  }
  &[open] .chevron {
    transform: rotate(180deg);
  }
  > p {
    margin-top: 0;
    margin-bottom: 12px;
  }
}
.spec {
  display: flex;
  flex-wrap: wrap;
  column-gap: 8px;
  margin-top: 3px;
  font-size: 12px;
  color: var(--muted);
  > span + span::before {
    content: '·';
    margin-right: 8px;
  }
}
.ffmpeg {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--muted);
  padding: 12px 0;
  border-top: 1px solid var(--line);
}
</style>
