<template>
  <div data-move="debug" class="debug-overlay">
    <div class="debug-title">
      {{ $t('playPage.gameDebugTitle') }} · {{ $t('playPage.' + health) }}
    </div>
    <div class="route-label">
      {{
        $t(
          'playPage.' +
            (stats.route === 'turn'
              ? 'viaTurn'
              : stats.route === 'direct'
                ? 'directRtc'
                : 'routeUnknown'),
        )
      }}
      · {{ $t('playPage.chartWindow') }}
    </div>
    <div class="stream-charts">
      <div v-for="line in charts" :key="line.metric" :style="{ color: line.color }">
        {{ line.label }} · {{ line.current }}
        <svg viewBox="0 0 116 25" preserveAspectRatio="none" aria-hidden="true">
          <path d="M0 24H116M0 12H116" stroke="#ffffff22" />
          <polyline :points="line.points" fill="none" stroke="currentColor" stroke-width="1.6" />
        </svg>
      </div>
    </div>
    <div v-if="stats.hot">{{ $t('playPage.tooHot') }}</div>
    <div v-if="effective.saving || stats.cellular">
      {{ effective.fps }} FPS · {{ effective.bitrate }} Mbit/s
    </div>
    <div v-if="stats.videoBytes != null">
      {{ $t('playPage.videoBytes') }} · {{ (stats.videoBytes / 1e6).toFixed(1) }} MB
    </div>
    <div>{{ $t('playPage.gameResolution') }}: {{ stats.resolution }}</div>
    <div>
      {{ $t('playPage.gameCodec') }}: {{ stats.codec }} {{ stats.decoder }}
      <span v-if="stats.hardwareAccelerated != null">
        · {{ stats.hardwareAccelerated ? 'HW' : 'SW' }}</span
      >
    </div>
    <div>
      FPS: {{ stats.fps }} / {{ stats.targetFps || effective.fps }}
      <span v-if="stats.averageFps != null"> · Ø {{ stats.averageFps }}</span>
    </div>
    <div v-if="(android || desktop) && stats.gapMs != null">
      {{ $t('playPage.gameFrameGap') }} · {{ stats.gapMs }} ms
    </div>
    <div v-if="(android || desktop) && stats.rendered != null">
      {{ $t('playPage.decodedFps') }} · {{ stats.decodedFps }} FPS ·
      {{ $t('playPage.renderSkipped') }} ≥ {{ stats.renderSkipped }}
      <span v-if="stats.frameP95 != null">
        · {{ $t('playPage.frameInterval') }} P95 {{ stats.frameP95.toFixed(1) }} ms</span
      >
    </div>
    <div>{{ $t('playPage.gameBitrate') }}: {{ stats.mbps }} Mbps</div>
    <div v-if="gpuPercent != null">{{ $t('playPage.streamGpuLoad') }} · {{ gpuPercent }}%</div>
    <div class="pipeline-times">
      <div v-for="stage in latencyStages" :key="stage.label">
        <span>{{ $t(stage.label) }}</span>
        <strong>{{ stage.value == null ? '—' : stage.value + ' ms' }}</strong>
      </div>
    </div>
    <div>{{ $t('playPage.gameJitter') }}: {{ stats.jitter }}ms</div>
    <div v-if="desktop && (stats.fastMotion || stats.dmaBuf)">
      {{
        [stats.fastMotion && 'Motion', stats.dmaBuf && 'DMA-BUF', stats.colorMode]
          .filter(Boolean)
          .join(' · ')
      }}
    </div>
    <div v-if="desktop && stats.encoderScale < 100">Encoder · {{ stats.encoderScale }} %</div>
    <div v-if="stats.gccMbps">GCC · {{ stats.gccMbps.toFixed(1) }} Mbit/s</div>
    <div v-if="stats.bufferMs != null">
      {{ $t('playPage.gameBuffer') }} · {{ stats.bufferMs }} ms
    </div>
    <div v-if="(android || (desktop && embedded)) && stats.renderMs != null">
      <q-btn
        dense
        flat
        no-caps
        size="sm"
        icon="mdi-timer-outline"
        :label="$t('playPage.inputTest')"
        @click.stop="$emit('probe')"
      />
      <span v-if="stats.inputProbe">{{
        Number(stats.inputProbe) > 0
          ? '≈ ' + stats.inputProbe + ' ms'
          : desktop && stats.inputProbe === 'ready'
            ? $t('playPage.desktopProbeReady')
            : $t('playPage.probe.' + stats.inputProbe)
      }}</span>
      <div v-if="stats.inputDispatchMs != null">
        {{ $t('playPage.inputDispatch') }} · {{ stats.inputDispatchMs }} ms
      </div>
    </div>
    <div v-if="stats.renderMs != null">
      {{ desktop ? $t('playPage.gameRender') : 'EGL' }} · {{ stats.renderMs.toFixed(1) }} ms
    </div>
    <q-btn
      v-if="desktop"
      dense
      flat
      no-caps
      icon="mdi-connection"
      :disable="stats.switching || interrupted"
      :loading="stats.switching"
      :label="$t('playPage.testHandoff')"
      @click.stop="$emit('handoff')"
    />
    <div v-if="desktop && stats.phone != null">
      {{ $t(stats.charging ? 'playPage.laptopPower' : 'playPage.laptopBattery') }} ·
      {{ stats.phone }} % <span v-if="batteryTime">· ≈ {{ batteryTime }}</span>
    </div>
    <div v-if="desktop && stats.gameGain != null">
      {{ $t('playPage.desktopGameAudio') }} · {{ Math.round(stats.gameGain * 100) }} %
    </div>
    <div v-if="desktop && stats.inputMs != null">
      {{ $t('playPage.gameLocalInput') }} · {{ stats.inputMs }} ms
    </div>
    <div v-if="stats.processMs != null">
      {{ $t('playPage.gameProcessing') }} · {{ stats.processMs }} ms
    </div>
    <div>
      {{ $t('playPage.gamePacketsLost') }}: {{ stats.packetsLost }} ·
      {{ (stats.loss || 0).toFixed(1) }}%
    </div>
    <div>{{ $t('playPage.gameFramesDecoded') }}: {{ stats.frames }}</div>
    <div>
      {{ $t('playPage.gameController') }}:
      {{
        controller.connected
          ? controller.name || $t('playPage.gameControllerConnected')
          : $t('playPage.gameControllerNone')
      }}
    </div>
  </div>
</template>
<script setup>
import { computed } from 'vue'

const props = defineProps({
  stats: { type: Object, required: true },
  charts: { type: Array, required: true },
  latencyStages: { type: Array, required: true },
  health: String,
  platform: String,
  interrupted: Boolean,
  embedded: Boolean,
  effective: { type: Object, required: true },
  controller: { type: Object, required: true },
  batteryTime: String,
  gpuPercent: Number,
})
defineEmits(['probe', 'handoff'])
const android = computed(() => props.platform === 'android')
const desktop = computed(() => props.platform === 'desktop')
</script>
<style scoped lang="scss">
.stream-charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 10px;
  margin: 6px 0;
  svg {
    display: block;
    width: 100%;
    height: 24px;
  }
}
.debug-overlay {
  max-width: min(94vw, 430px);
  max-height: calc(100dvh - 60px);
  overflow: auto;
  position: absolute;
  top: 48px;
  right: 12px;
  background: var(--game-panel);
  color: #ddf5ff;
  font-family: 'Courier New', monospace;
  font-size: 12px;
  padding: 10px 14px;
  border-radius: 6px;
  border: 1px solid rgba(0, 255, 0, 0.3);
  z-index: 20;
  pointer-events: auto;
  line-height: 1.4;

  .pipeline-times {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 5px 16px;
    margin: 8px 0;
    padding: 7px 0;
    border-block: 1px solid #ffffff24;
    div {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 4px;
    }
    strong {
      color: #8dcfff;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }
  }

  .debug-title {
    font-weight: bold;
    color: #0ff;
    margin-bottom: 4px;
    font-size: 13px;
  }
}
</style>
