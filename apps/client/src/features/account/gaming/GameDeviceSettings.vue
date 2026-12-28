<template>
  <GameSettingsGroup :title="t('playPage.gameDevice')">
    <q-expansion-item icon="mdi-monitor" :label="t('settings.gameQuality')" :caption="summary">
      <div class="q-pa-md column items-stretch q-gutter-y-md">
        <q-select
          :model-value="device.resolution"
          @update:model-value="update('resolution', $event)"
          outlined
          dense
          emit-value
          map-options
          :label="t('playPage.gameResolution')"
          :options="resolutionOptions"
        />
        <HeroPreviewRate
          :model-value="device.heroFps"
          @update:model-value="update('heroFps', $event)"
        />
        <q-select
          v-if="android"
          :model-value="device.framePacing"
          @update:model-value="update('framePacing', $event)"
          outlined
          dense
          emit-value
          map-options
          :label="t('playPage.framePacing')"
          :options="
            pacingModes.map((value) => ({ value, label: t('playPage.pacingModes.' + value) }))
          "
        />
        <q-toggle
          :model-value="device.warnings"
          @update:model-value="update('warnings', $event)"
          :label="t('playPage.streamWarnings')"
        />
        <template v-if="android">
          <q-separator />
          <q-btn-toggle
            v-model="network"
            no-caps
            spread
            unelevated
            toggle-color="primary"
            :aria-label="t('settings.gameNetwork')"
            :options="[
              { label: 'Wi-Fi', value: 'wifi', icon: 'mdi-wifi' },
              { label: t('playPage.cellular'), value: 'cellular', icon: 'mdi-signal-cellular-3' },
            ]"
          />
          <div class="text-caption text-grey-5">{{ t('settings.gameNetworkHint') }}</div>
        </template>
        <div>
          <div>{{ t('playPage.fpsCap') }} · {{ device.fps }}</div>
          <q-slider
            :model-value="device.fps"
            :min="15"
            :max="120"
            :step="5"
            label
            :aria-label="t('playPage.fpsCap')"
            @update:model-value="update('fps', $event)"
          />
        </div>
        <q-toggle
          :model-value="!device.bitrate"
          :label="t('settings.gameAutoRate')"
          @update:model-value="update('bitrate', $event ? 0 : suggestedRate)"
        />
        <div v-if="device.bitrate">
          <div>{{ t('playPage.gameBitrate') }} · {{ device.bitrate }} Mbit/s</div>
          <q-slider
            :model-value="device.bitrate"
            :min="1"
            :max="150"
            label
            :aria-label="t('playPage.gameBitrate')"
            @update:model-value="update('bitrate', $event)"
          />
        </div>
        <q-toggle
          :model-value="device.adaptive"
          :label="t(android ? 'playPage.adaptiveAndroid' : 'playPage.adaptive')"
          @update:model-value="update('adaptive', $event)"
        />
      </div>
    </q-expansion-item>

    <q-expansion-item
      icon="mdi-volume-high"
      :label="t('playPage.audioMixer')"
      :caption="audioSummary"
    >
      <div class="q-pa-md">
        <div v-for="channel in channels" :key="channel">
          {{ t('settings.' + channel) }} · {{ device[channel] }}%
          <q-slider
            :model-value="device[channel]"
            @update:model-value="update(channel, $event)"
            :min="0"
            :max="100"
            label
            :aria-label="t('settings.' + channel)"
          />
        </div>
      </div>
    </q-expansion-item>

    <q-expansion-item
      v-if="android"
      icon="mdi-leaf"
      :label="t('playPage.energySaver')"
      :caption="t(device.energySaver ? 'common.enabled' : 'common.disabled')"
    >
      <div class="q-pa-md">
        <q-toggle
          :model-value="device.energySaver"
          @update:model-value="update('energySaver', $event)"
          :label="t('playPage.energySaver')"
        />
        <div class="text-caption text-grey-5">{{ t('playPage.energyHint') }}</div>
        <div v-if="device.energySaver" class="q-mt-md">
          {{ t('playPage.playTarget') }} ·
          {{ device.playMinutes ? device.playMinutes + ' min' : t('playPage.automatic') }}
          <q-slider
            :model-value="device.playMinutes"
            @update:model-value="update('playMinutes', $event)"
            :min="0"
            :max="240"
            :step="15"
            label
            :aria-label="t('playPage.playTarget')"
          />
        </div>
      </div>
    </q-expansion-item>
  </GameSettingsGroup>
  <GamingControls>
    <template #controller>
      <q-separator class="q-my-md" />

      <div v-if="android" class="text-caption text-grey-5 q-mb-sm">
        {{ t('settings.padGuide') }}
      </div>
      <q-toggle
        :model-value="device.rumble"
        @update:model-value="update('rumble', $event)"
        :label="t(android ? 'settings.gameRumble' : 'settings.padRumble')"
      />
      <div v-if="device.rumble" class="q-mt-sm">
        <div>{{ t('playPage.rumbleStrength') }} · {{ device.rumbleStrength }}%</div>
        <q-slider
          :model-value="device.rumbleStrength"
          @update:model-value="update('rumbleStrength', $event)"
          :min="0"
          :max="100"
          :step="5"
          label
          :aria-label="t('playPage.rumbleStrength')"
        />
      </div>
    </template>
    <q-expansion-item v-if="touch" icon="mdi-dock-top" :label="t('playPage.gameToolbar')">
      <div class="q-pa-md column items-start">
        <q-toggle
          v-for="key in gameToolbarKeys(android)"
          :key="key"
          :label="t('playPage.' + key)"
          :model-value="!device.hiddenTools.includes(key)"
          @update:model-value="toggleTool(key, $event)"
        />
      </div>
    </q-expansion-item>
  </GamingControls>
  <p v-if="error" role="alert" class="text-red-3 q-mt-sm">{{ t('settings.gameSaveError') }}</p>
</template>

<script setup>
import GameSettingsGroup from './GameSettingsGroup.vue'
import GamingControls from './GamingControls.vue'
import { computed } from 'vue'
import HeroPreviewRate from './HeroPreviewRate.vue'
import { useGameDevicePreferences } from './useGameDevicePreferences'
import { useI18n } from 'vue-i18n'
import { isAndroidApp } from 'src/platform/runtime'
import {
  gameResolutionOptions,
  gameToolbarKeys,
  hasTouchGameControls,
  pacingModes,
  displaySize,
  streamSize,
  webVideoRate,
} from 'src/features/gaming/sessions/gamePreferences'

const { t } = useI18n()
const android = isAndroidApp()
const touch = android || hasTouchGameControls()
const channels = [...(android ? [] : ['gameVolume']), 'pipGameVolume', 'pipVideoVolume']
const resolutionOptions = computed(() => gameResolutionOptions(t, { android }))
const {
  settings: device,
  network,
  update,
  error,
} = useGameDevicePreferences(
  android ? (navigator.connection?.type === 'cellular' ? 'cellular' : 'wifi') : null,
)
const audioSummary = computed(() =>
  t('settings.gameMixSummary', {
    game: device.value.pipGameVolume,
    video: device.value.pipVideoVolume,
  }),
)
const suggestedRate = computed(
  () =>
    webVideoRate({ ...device.value, bitrate: 0 }, streamSize(device.value, displaySize())) / 1000,
)
const summary = computed(() =>
  [
    resolutionOptions.value.find((o) => o.value === device.value.resolution)?.label ??
      device.value.resolution,
    android && (network.value === 'wifi' ? 'Wi-Fi' : t('playPage.cellular')),
    device.value.fps + ' FPS',
    device.value.bitrate ? device.value.bitrate + ' Mbit/s' : t('settings.gameAutoRate'),
  ]
    .filter(Boolean)
    .join(' · '),
)

function toggleTool(key, shown) {
  const hidden = device.value.hiddenTools
  update('hiddenTools', shown ? hidden.filter((k) => k !== key) : [...hidden, key])
}
</script>
