<template>
  <GameSettingsGroup :title="t('playPage.gameDevice')">
    <q-expansion-item icon="mdi-monitor" :label="t('settings.gameQuality')" :caption="summary">
      <div class="q-pa-md column items-stretch q-gutter-y-md">
        <q-select
          v-model="device.resolution"
          outlined
          dense
          emit-value
          map-options
          :label="t('playPage.gameResolution')"
          :options="resolutionOptions"
        />
        <q-select
          v-if="android"
          v-model="device.framePacing"
          outlined
          dense
          emit-value
          map-options
          :label="t('playPage.framePacing')"
          :options="
            pacingModes.map((value) => ({ value, label: t('playPage.pacingModes.' + value) }))
          "
        />
        <q-toggle v-model="device.warnings" :label="t('playPage.streamWarnings')" />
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
          <div>{{ t('playPage.fpsCap') }} · {{ profile.fps }}</div>
          <q-slider
            :model-value="profile.fps"
            :min="15"
            :max="120"
            :step="5"
            label
            :aria-label="t('playPage.fpsCap')"
            @update:model-value="updateProfile({ fps: $event })"
          />
        </div>
        <q-toggle
          :model-value="!profile.bitrate"
          :label="t('settings.gameAutoRate')"
          @update:model-value="updateProfile({ bitrate: $event ? 0 : suggestedRate })"
        />
        <div v-if="profile.bitrate">
          <div>{{ t('playPage.gameBitrate') }} · {{ profile.bitrate }} Mbit/s</div>
          <q-slider
            :model-value="profile.bitrate"
            :min="1"
            :max="150"
            label
            :aria-label="t('playPage.gameBitrate')"
            @update:model-value="updateProfile({ bitrate: $event })"
          />
        </div>
        <q-toggle
          :model-value="profile.adaptive"
          :label="t(android ? 'playPage.adaptiveAndroid' : 'playPage.adaptive')"
          @update:model-value="updateProfile({ adaptive: $event })"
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
            v-model="device[channel]"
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
        <q-toggle v-model="device.energySaver" :label="t('playPage.energySaver')" />
        <div class="text-caption text-grey-5">{{ t('playPage.energyHint') }}</div>
        <div v-if="device.energySaver" class="q-mt-md">
          {{ t('playPage.playTarget') }} ·
          {{ device.playMinutes ? device.playMinutes + ' min' : t('playPage.automatic') }}
          <q-slider
            v-model="device.playMinutes"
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
        v-model="device.rumble"
        :label="t(android ? 'settings.gameRumble' : 'settings.padRumble')"
      />
      <div v-if="device.rumble" class="q-mt-sm">
        <div>{{ t('playPage.rumbleStrength') }} · {{ device.rumbleStrength }}%</div>
        <q-slider
          v-model="device.rumbleStrength"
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
</template>

<script setup>
import GameSettingsGroup from './GameSettingsGroup.vue'
import GamingControls from './GamingControls.vue'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { isAndroidApp } from 'src/utils/desktopPlatform'
import {
  gameProfile,
  gameProfilePatch,
  gameResolutionOptions,
  gameToolbarKeys,
  hasTouchGameControls,
  pacingModes,
  readPreferences,
  writePreferences,
  displaySize,
  streamSize,
  webVideoRate,
} from 'src/features/gaming/sessions/gamePreferences'

const { t } = useI18n()
const android = isAndroidApp()
const touch = android || hasTouchGameControls()
const channels = [...(android ? [] : ['gameVolume']), 'pipGameVolume', 'pipVideoVolume']
const resolutionOptions = computed(() => gameResolutionOptions(t, { android }))
const device = ref(readPreferences())
const audioSummary = computed(() =>
  t('settings.gameMixSummary', {
    game: device.value.pipGameVolume,
    video: device.value.pipVideoVolume,
  }),
)
const network = ref(
  android ? (navigator.connection?.type === 'cellular' ? 'cellular' : 'wifi') : null,
)
const profile = computed(() => gameProfile(device.value, network.value))
const suggestedRate = computed(
  () =>
    webVideoRate(
      { ...device.value, fps: profile.value.fps, bitrate: 0 },
      streamSize(device.value, displaySize()),
    ) / 1000,
)
const summary = computed(() =>
  [
    resolutionOptions.value.find((o) => o.value === device.value.resolution)?.label ??
      device.value.resolution,
    android && (network.value === 'wifi' ? 'Wi-Fi' : t('playPage.cellular')),
    profile.value.fps + ' FPS',
    profile.value.bitrate ? profile.value.bitrate + ' Mbit/s' : t('settings.gameAutoRate'),
  ]
    .filter(Boolean)
    .join(' · '),
)

function updateProfile(patch) {
  Object.assign(
    device.value,
    gameProfilePatch(readPreferences(), network.value, { ...profile.value, ...patch }),
  )
}

function toggleTool(key, shown) {
  device.value.hiddenTools = shown
    ? device.value.hiddenTools.filter((k) => k !== key)
    : [...device.value.hiddenTools, key]
}

// Other controls on this page also save preferences. Only merge changed fields.
watch(
  () => ({ ...device.value }),
  (next, previous) => {
    const latest = readPreferences()
    for (const key of Object.keys(next)) {
      if (next[key] !== previous[key]) latest[key] = next[key]
    }
    writePreferences(latest)
  },
)
</script>
