<template>
  <button
    type="button"
    class="stream-status"
    :aria-label="$t('playPage.gameDebug')"
    :aria-pressed="debug"
    @click="debug = !debug"
  >
    <q-icon
      v-if="stats?.hot"
      name="mdi-thermometer-alert"
      color="orange-4"
      :aria-label="$t('playPage.tooHot')"
    />
    <q-icon
      v-else-if="!android && !desktop && effective.saving"
      name="mdi-leaf"
      color="green-4"
      :aria-label="$t('playPage.energySaver')"
    />
    <q-icon
      v-if="stats?.cellular"
      name="mdi-signal-cellular-3"
      :aria-label="$t('playPage.cellular')"
    />
    <q-icon v-if="touchDevice && !shown('fpsPing')" name="mdi-chart-line" size="18px" />
    <span
      v-if="
        (android ||
          (desktop && (stats?.phone != null || (controllerConnected && stats?.battery != null)))) &&
        shown('gameBattery')
      "
      class="quality batteries"
    >
      <span
        v-if="android || stats?.phone != null"
        :aria-label="$t('playPage.' + power.label)"
        :class="{ slow: isLow(stats?.phone) }"
      >
        <q-icon :name="power.icon" :color="stats?.charging ? 'green-4' : undefined" />
        {{ battery(stats?.phone) }}
      </span>
      <span
        v-if="batteryTime"
        class="battery-time"
        :aria-label="$t('playPage.batteryTime', { minutes: device.minutes })"
        >≈ {{ batteryTime }}</span
      >
      <span
        v-if="controllerConnected && !stats?.needsAccess && (android || stats?.battery != null)"
        :class="{ slow: isLow(stats?.battery) }"
        :aria-label="$t('playPage.controllerBattery')"
      >
        <q-icon :name="controllerIcon" />
        {{ battery(stats?.battery) }}
      </span>
    </span>
    <span v-if="shown('gameClock')" class="quality session-clock">
      <time :aria-label="$t('playPage.localTime')"
        ><q-icon name="mdi-clock-outline" /> {{ localTime }}</time
      >
      <span
        v-if="sessionTime"
        class="session-time"
        role="timer"
        :aria-label="$t('playPage.sessionTime')"
      >
        <q-icon name="mdi-timer-outline" /> {{ sessionTime }}
      </span>
    </span>
    <span v-if="touchDevice && shown('fpsPing')" class="quality">
      <span class="fps">{{ Math.round(stats?.fps || 0) }} FPS</span>
      <span
        :class="{ slow: health === 'qualityPoor', fair: health === 'qualityFair' }"
        :title="$t('playPage.' + health)"
      >
        <q-icon name="mdi-signal" size="15px" /> {{ ping ?? '—' }} ms
      </span>
    </span>
    <span
      v-if="touchDevice && shown('gameBitrate')"
      class="quality bitrate"
      :title="$t('playPage.gameBitrate')"
    >
      <q-icon name="mdi-download-network-outline" size="18px" aria-hidden="true" />
      <strong>{{ interrupted ? '—' : (stats?.mbps ?? '—') }}</strong>
      <span>Mbit/s</span>
    </span>
    <span v-else-if="!touchDevice" class="stats-text text-caption text-grey-5 q-ml-sm">
      {{ stats.mbps }} Mbps | {{ stats.fps }} fps | {{ ping ?? '—' }} ms
    </span>
    <span
      v-if="broadcast?.viewers != null || (broadcast?.relay && broadcast.status === 'live')"
      class="quality twitch-viewers"
      :title="broadcast.viewerLabel"
      :aria-label="broadcast.viewerLabel"
    >
      <q-icon name="mdi-eye-outline" size="16px" aria-hidden="true" />
      <strong
        >{{ broadcast.viewers ?? '–'
        }}{{ broadcast.partial && broadcast.viewers != null ? '+' : '' }}</strong
      >
    </span>
  </button>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  diagnostics: { type: Object, required: true },
  tuning: { type: Object, required: true },
  touch: { type: Object, required: true },
  broadcast: Object,
  controllerConnected: Boolean,
  controllerIcon: String,
  interrupted: Boolean,
  sessionTime: String,
  localTime: String,
})
const debug = defineModel('debug', { type: Boolean, required: true })
const { stats, ping, health } = props.diagnostics
const { touchDevice, shown } = props.touch
const { android, desktop, effective, batteryTime, device } = props.tuning

const isLow = (level) => level != null && level <= 15
const battery = (level) => (level == null ? '—' : level + '%')
const power = computed(() => {
  const charging = stats.value?.charging
  if (desktop)
    return charging
      ? { label: 'laptopPower', icon: 'mdi-power-plug' }
      : { label: 'laptopBattery', icon: 'mdi-laptop' }
  return charging
    ? { label: 'phoneCharging', icon: 'mdi-cellphone-charging' }
    : { label: 'phoneBattery', icon: 'mdi-cellphone' }
})
</script>
<style scoped lang="scss">
.stream-status {
  display: flex;
  align-items: center;
  flex: none;
  min-height: 44px;
  padding: 0 3px;
  border: 0;
  border-radius: 12px;
  color: inherit;
  background: transparent;
  cursor: pointer;
  &:active,
  &[aria-pressed='true'] {
    background: #ffffff20;
  }
}
.quality.session-clock {
  flex: none;
  align-items: flex-start;
  color: white;
  font-weight: 600;
  time,
  .session-time {
    display: flex;
    align-items: center;
    gap: 4px;
  }
  .session-time {
    font-weight: 500;
    color: #c4d9ef;
  }
}
.quality {
  display: flex;
  flex-direction: column;
  line-height: 1.1;
  .fps {
    color: white;
    font-weight: 600;
  }
  align-items: center;
  gap: 4px;
  margin-inline: 5px;
  font-variant-numeric: tabular-nums;
  color: #8ce5b5;
  font-size: 12px;
}
.quality.bitrate {
  display: grid;
  grid-template-columns: auto auto;
  color: white;
  strong {
    font-weight: 600;
  }
  .q-icon {
    grid-row: 1 / 3;
  }
}
.batteries {
  display: grid;
  justify-items: start;
  .battery-time {
    color: #c4d9ef;
  }
  .battery-time:not(:last-child) {
    grid-column: 2;
    grid-row: 1;
  }
  align-items: flex-start;
  color: #e4edf9;
  .q-icon {
    font-size: 14px;
  }
}
.slow {
  color: #ffb56a;
}
.quality .fair {
  color: #ffd184;
}
.stats-text {
  font-size: 11px;
}
</style>
