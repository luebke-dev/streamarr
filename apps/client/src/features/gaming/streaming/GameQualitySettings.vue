<template>
  <div class="quick-quality">
    <strong>{{ $t('playPage.gameResolution') }} · {{ stats?.resolution }}</strong>
    <div class="row">
      <q-btn
        v-for="size in resolutions"
        :key="size"
        dense
        flat
        no-caps
        :label="size"
        @click="$emit('resize', size)"
      />
    </div>
    <strong v-if="android || (desktop && network)"
      ><q-icon
        :name="
          network === 'ethernet'
            ? 'mdi-ethernet'
            : network === 'wifi'
              ? 'mdi-wifi'
              : 'mdi-signal-cellular-3'
        "
      />
      {{ $t('playPage.networkProfile') }} ·
      {{
        network === 'cellular'
          ? $t('playPage.cellular')
          : network === 'ethernet' || linkInfo.ethernet
            ? 'Ethernet'
            : 'Wi-Fi'
      }}
      <template v-if="network === 'wifi' && linkInfo.frequency">
        ·
        {{ linkInfo.frequency >= 5925 ? 6 : linkInfo.frequency >= 4900 ? 5 : 2.4 }}
        GHz</template
      ></strong
    >
    <label
      >{{ $t('playPage.fpsCap') }} · {{ stats?.targetFps || effective.fps }} /
      {{ quality.fps }}
      <input
        type="range"
        min="15"
        :max="maxFps"
        step="5"
        v-model.number="quality.fps"
        @input="queueQuality"
      />
      <small v-if="android && quality.fps > sourceFps">{{
        $t('playPage.nextFps', { fps: sourceFps })
      }}</small>
    </label>
    <label
      >{{ stats?.target || quality.bitrate }} / {{ quality.bitrate }} Mbit/s
      <input
        type="range"
        min="1"
        max="150"
        v-model.number="quality.bitrate"
        @input="setManualRate"
      />
    </label>
    <div v-if="android || desktop">
      <strong>{{ $t('playPage.framePacing') }}</strong>
      <div class="row">
        <q-btn
          v-for="mode in pacingModes"
          :key="mode"
          dense
          flat
          no-caps
          :aria-pressed="quality.framePacing === mode"
          :color="quality.framePacing === mode ? 'light-blue-3' : 'white'"
          :label="$t('playPage.pacingModes.' + mode)"
          @click="changePacing(mode)"
        />
      </div>
      <div v-if="android" class="text-caption">{{ $t('playPage.pacingHint') }}</div>
    </div>
    <q-toggle
      v-model="warningsEnabled"
      dense
      :label="$t('playPage.streamWarnings')"
      @update:model-value="saveWarnings"
    />
    <q-toggle
      v-if="canOverride"
      :model-value="individualQuality"
      dense
      :label="$t('playPage.gameQualityOverride')"
      @update:model-value="changeQualityScope"
    />
    <q-toggle
      v-model="quality.adaptive"
      dense
      :label="$t(android ? 'playPage.adaptiveAndroid' : 'playPage.adaptive')"
      @update:model-value="changeAdaptation"
    />
    <q-toggle
      v-if="rumbleLabel"
      v-model="quality.rumble"
      dense
      :label="$t(rumbleLabel)"
      @update:model-value="tuneQuality"
    />
    <label v-if="rumbleLabel && quality.rumble">
      {{ $t('playPage.rumbleStrength') }} · {{ quality.rumbleStrength }}%
      <input
        type="range"
        min="0"
        max="100"
        step="5"
        v-model.number="quality.rumbleStrength"
        @change="tuneQuality"
      />
    </label>
    <details v-if="android || desktop">
      <summary>{{ $t('playPage.energySaver') }}</summary>
      <q-toggle
        dense
        v-model="quality.energySaver"
        :label="$t('playPage.energySaver')"
        @update:model-value="tuneQuality"
      />
      <p class="text-caption">
        {{ $t(desktop ? 'playPage.desktopEnergyHint' : 'playPage.energyHint') }}
      </p>
      <label v-if="quality.energySaver">
        {{ $t('playPage.playTarget') }} ·
        {{ quality.playMinutes ? quality.playMinutes + ' min' : $t('playPage.automatic') }}
        <input
          type="range"
          min="0"
          max="240"
          step="15"
          v-model.number="quality.playMinutes"
          @change="tuneQuality"
        />
      </label>
      <p class="text-caption">
        {{
          device.charging
            ? $t(desktop ? 'playPage.laptopPower' : 'playPage.phoneCharging')
            : device.minutes == null
              ? $t('playPage.batteryLearning')
              : $t('playPage.batteryTime', { minutes: device.minutes })
        }}
        <span v-if="quality.energySaver && quality.playMinutes && device.remaining != null">
          · {{ $t('playPage.targetLeft', { minutes: device.remaining }) }}
        </span>
      </p>
    </details>
    <details v-if="touchDevice">
      <summary>{{ $t('playPage.gameToolbar') }}</summary>
      <div class="bar-options">
        <q-toggle
          v-for="key in gameToolbarKeys(android)"
          :key="key"
          dense
          :model-value="shown(key)"
          :label="$t('playPage.' + key)"
          @update:model-value="toggleTool(key)"
        />
      </div>
    </details>

    <div class="text-caption">
      {{ $t('playPage.' + health) }} · {{ $t('playPage.packetLoss') }} ·
      {{ (stats?.loss || 0).toFixed(1) }}%
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { gameToolbarKeys, pacingModes } from 'src/features/gaming/sessions/gamePreferences'
import { gameResolutions as resolutions } from 'src/shared/devices/gameCapabilities'

const props = defineProps({
  touch: { type: Object, required: true },
  tuning: { type: Object, required: true },
  stats: Object,
  controllerConnected: Boolean,
  phoneRumble: Boolean,
  health: String,
})
defineEmits(['resize'])
const {
  android,
  desktop,
  network,
  linkInfo,
  quality,
  sourceFps,
  effective,
  maxFps,
  canOverride,
  warningsEnabled,
  saveWarnings,
  device,
  individualQuality,
  changeQualityScope,
  changePacing,
  changeAdaptation,
  tuneQuality,
  queueQuality,
  setManualRate,
} = props.tuning
const { touchDevice, shown, toggleTool } = props.touch
const rumbleLabel = computed(() => {
  if (desktop || props.controllerConnected) return 'settings.padRumble'
  return props.phoneRumble ? 'playPage.phoneRumble' : ''
})
</script>

<style lang="scss" scoped>
.bar-options {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px 6px;
  font-size: 13px;
}
.quick-quality {
  details {
    margin: 8px 0;
    border-top: 1px solid #ffffff26;
  }
  summary {
    cursor: pointer;
    padding: 10px 0;
    font-weight: 600;
  }
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid #fff3;
  .q-btn {
    font-size: 11px;
  }
}
</style>
