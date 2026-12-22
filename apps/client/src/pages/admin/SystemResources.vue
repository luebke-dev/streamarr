<template>
  <div class="resource-panel">
    <div v-if="failed || isStale(snapshot)" class="message text-warning" role="status">
      {{ tr(failed ? 'unavailable' : 'stale') }}
    </div>
    <q-skeleton v-else-if="!snapshot" height="112px" />
    <div v-else-if="!latest" class="message">{{ tr('waiting') }}</div>
    <template v-else>
      <article v-for="group in groups" :key="group.id" class="node">
        <header>
          <q-icon :name="group.id === 'api' ? 'mdi-server-outline' : 'mdi-server-network'" />
          <strong>{{ group.name }}</strong>
          <span v-if="group.status === 'unavailable'" class="text-warning">
            {{ tr('noSample') }}
          </span>
          <span v-else-if="group.status === 'gpu_only'">{{ tr('gpuOnly') }}</span>
          <span v-else-if="group.id === 'api'">{{ tr('sample', { time: sampleTime }) }}</span>
          <span v-else class="text-teal-4">{{ tr('ok') }}</span>
        </header>
        <div v-for="row in group.rows" :key="row.id" :class="{ device: row.name }">
          <div v-if="row.name" class="device-name">
            <q-icon name="mdi-expansion-card" />{{ row.name }}
          </div>
          <div class="meters">
            <div
              v-for="metric in row.metrics"
              :key="metric.key"
              :class="metric.rate ? 'rate' : 'meter'"
            >
              <q-icon
                v-if="metric.rate"
                :name="metric.key === 'rx_bps' ? 'mdi-arrow-down' : 'mdi-arrow-up'"
              />
              <span>{{ metric.title }}</span>
              <b>{{ metric.value }}</b>
              <progress
                v-if="metric.ratio != null"
                :aria-label="(row.name || group.name) + ' ' + metric.title"
                :value="metric.ratio"
                :style="{ '--tone': metric.color }"
              />
            </div>
          </div>
        </div>
        <div
          v-if="
            group.status !== 'unavailable' &&
            group.id !== 'api' &&
            !group.rows.some((row) => row.name)
          "
          class="no-gpu"
        >
          {{ tr('noGpu') }}
        </div>
      </article>
    </template>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { isStale, resourceGroups } from './systemResources'

const props = defineProps({ snapshot: Object, failed: Boolean })
const { t, locale } = useI18n()
const tr = (key, values) => t('systemMonitor.' + key, values || {})
const latest = computed(() => props.snapshot?.history?.at(-1))
const groups = computed(() => resourceGroups(latest.value ? [latest.value] : [], tr))
const sampleTime = computed(() => new Date(latest.value.at * 1000).toLocaleTimeString(locale.value))
</script>

<style scoped>
.resource-panel {
  container-type: inline-size;
  color: #b6bbc3;
  font-size: 13px;
}
.node,
.message {
  padding: 14px var(--pad);
  border-top: 1px solid #ffffff14;
}
header,
.device-name,
.meter,
.rate {
  display: flex;
  gap: 7px;
  align-items: center;
  min-width: 0;
  overflow-wrap: anywhere;
}
header {
  flex-wrap: wrap;
}
header strong {
  color: #f5f6fa;
  font-size: 14px;
  font-weight: 600;
}
header span {
  margin-left: auto;
  font-size: 12px;
}
header i,
.rate i {
  color: #83c0ff;
  font-size: 17px;
}
.meters {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr) auto;
  grid-template-rows: auto auto;
  gap: 3px 22px;
  margin-top: 9px;
}
.meter {
  flex-wrap: wrap;
  align-self: center;
  grid-row: span 2;
  gap: 5px;
}
b {
  margin-left: auto;
  color: #f1f3f6;
  font-weight: 500;
}
.device {
  margin-top: 13px;
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.65fr);
  gap: 12px;
}
.device-name {
  color: #e2e6ee;
}
.device-name i {
  color: #56e0bc;
  font-size: 17px;
}
.device .meters {
  margin: 0;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.65fr);
}
.no-gpu {
  margin-top: 6px;
}
progress {
  appearance: none;
  width: 100%;
  height: 4px;
  border: none;
  border-radius: 2px;
  background: #ffffff19;
  overflow: hidden;
}
progress::-webkit-progress-bar {
  background: transparent;
}
progress::-webkit-progress-value {
  background: var(--tone);
}
progress::-moz-progress-bar {
  background: var(--tone);
}
@container (max-width: 600px) {
  .device {
    grid-template-columns: 1fr;
    gap: 6px;
  }
  .meters,
  .device .meters {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.5fr);
    gap: 8px 14px;
  }
  .meter {
    grid-row: auto;
  }
  .rate {
    gap: 4px;
  }
  .rate span {
    position: absolute;
    clip-path: inset(50%);
  }
  .rate b {
    margin: 0;
  }
}
</style>
