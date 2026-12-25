<template>
  <div v-if="snapshot" class="downloader-activity">
    <div class="activity-toolbar">
      <span class="connections">
        <q-icon :name="torrent ? 'mdi-account-network-outline' : 'mdi-lan-connect'" size="17px" />
        {{ label(torrent ? 'peers' : 'connections') }}
        <strong>{{ count(snapshot.connections) }}</strong>
      </span>
      <DownloaderLimit
        v-if="entry && snapshot.speed_limit_kbps != null"
        :monitor="monitor"
        :entry="entry"
        :torrent="torrent"
      />
      <q-btn
        v-if="entry"
        class="queue-action"
        dense
        no-caps
        flat
        :color="snapshot.paused ? 'light-blue-3' : 'grey-3'"
        :icon="snapshot.paused ? 'mdi-play' : 'mdi-pause'"
        :label="label(action)"
        :aria-label="label(action) + ' · ' + entry.label"
        :loading="monitor.changing"
        :disable="monitor.saving"
        @click="monitor.change(entry.guid, !snapshot.paused)"
      />
    </div>
    <p v-if="monitor.error" class="text-warning queue-error" role="alert">
      {{ label(monitor.error) }}
    </p>
    <EntryMetrics class="job-stats" :items="metrics" />
    <DownloaderTunnelStats v-if="snapshot.wireguard.enabled" :status="snapshot.wireguard" />
  </div>
  <p v-else-if="!monitor.reading" class="activity-unavailable text-warning" role="status">
    {{ label('unavailable') }}
  </p>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import EntryMetrics from 'src/shared/components/lists/EntryMetrics.vue'
import DownloaderTunnelStats from './DownloaderTunnelStats.vue'
import DownloaderLimit from './DownloaderLimit.vue'

const props = defineProps({
  monitor: { type: Object, required: true },
  entry: { type: Object, default: null },
  torrent: Boolean,
})
const { t, locale } = useI18n()
const snapshot = computed(() => props.monitor.snapshot)
const action = computed(() => (snapshot.value.paused ? 'resume' : 'pause'))
const label = (key) => t('adminDownloaders.activity.' + key)
const count = (n) => n.toLocaleString(locale.value)
const metrics = computed(() =>
  [
    'active',
    'queued',
    'paused',
    'completed',
    'failed',
    'cancelled',
    ...(snapshot.value.counts.seeding ? ['seeding'] : []),
  ].map((key) => ({
    key,
    label: label(key),
    value: count(snapshot.value.counts[key]),
    warning: key === 'failed' && snapshot.value.counts.failed > 0,
  })),
)
</script>

<style scoped lang="scss">
.downloader-activity,
.activity-unavailable {
  padding: 0 var(--inset) 16px;
  margin: 0;
}
.activity-toolbar,
.connections {
  display: flex;
  align-items: center;
  gap: 6px;
}
.activity-toolbar {
  justify-content: space-between;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.connections {
  margin-right: auto;
  color: #b3bbc6;
  font-size: 13px;
  strong {
    color: white;
  }
}
.queue-action {
  min-height: 40px;
  padding-inline: 8px;
  font-size: 13px;
}
.queue-error {
  margin: 0 0 12px;
}
@container services (max-width: 480px) {
  .connections {
    flex-basis: 100%;
  }
}
@container services (min-width: 700px) {
  .downloader-activity,
  .activity-unavailable {
    padding-left: calc(var(--inset) + 50px);
  }
}
</style>
