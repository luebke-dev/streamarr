<template>
  <GameSettingsGroup :title="t('playPage.gameDevice')">
    <template #actions>
      <q-btn flat no-caps icon="mdi-restore" :label="t('common.reset')" @click="reset" />
    </template>
    <q-expansion-item
      v-for="group in groups"
      :key="group.key"
      :icon="group.icon"
      :label="group.label"
      :caption="group.summary"
    >
      <div class="q-pa-md">
        <template v-if="group.key === 'quality'">
          <p class="text-caption">
            {{ t('desktopGame.nextLaunch') }}
          </p>
          <q-btn-toggle
            v-model="network"
            no-caps
            unelevated
            spread
            class="q-mb-sm"
            :aria-label="t('settings.gameNetwork')"
            :options="[
              { value: 'default', label: t('playPage.layoutDefault') },
              { value: 'ethernet', label: 'LAN' },
              { value: 'wifi', label: 'Wi-Fi' },
              { value: 'cellular', label: t('playPage.cellular') },
            ]"
          />
          <div v-if="network !== 'default'" class="text-caption q-mb-sm">
            {{ t('desktopGame.networkHint') }}
          </div>
        </template>
        <div class="desktop-fields">
          <q-select
            v-for="[key, title, choices] in fields.filter(([key]) => group.fields.includes(key))"
            :key="key"
            :model-value="
              key === 'decoder' && settings.codec === 'hevc444' ? 'software' : settings[key]
            "
            @update:model-value="update(key, $event)"
            :disable="key === 'decoder' && settings.codec === 'hevc444'"
            :options="choices"
            emit-value
            map-options
            dense
            outlined
            :label="title"
          />
        </div>
        <template v-if="group.key === 'quality'">
          <HeroPreviewRate
            :model-value="settings.heroFps"
            @update:model-value="update('heroFps', $event)"
          />
          <div class="q-mt-md row items-center">
            <q-toggle
              :model-value="!settings.bitrate"
              @update:model-value="update('bitrate', $event ? 0 : rate)"
              :label="t('settings.gameAutoRate')"
            />
            <q-space /><strong>{{ size.width }} × {{ size.height }} · {{ rate }} Mbit/s</strong>
          </div>
          <q-slider
            v-if="settings.bitrate"
            :model-value="settings.bitrate"
            @update:model-value="update('bitrate', $event)"
            :aria-label="t('playPage.gameBitrate')"
            :min="1"
            :max="150"
            label
          />
          <q-banner
            v-if="size.width > h264.width"
            class="q-mt-sm text-orange-3 bg-transparent"
            rounded
          >
            {{ t('desktopGame.h264Hint', { width: h264.width, height: h264.height }) }}
          </q-banner>
          <q-banner
            v-if="settings.codec === 'hevc444'"
            class="q-mt-sm text-orange-3 bg-transparent"
            rounded
          >
            {{ t('desktopGame.fullChroma') }}
          </q-banner>
        </template>
        <DesktopGameToggles :fields="toggles[group.key]" :settings="settings" @update="update" />
      </div>
    </q-expansion-item>
  </GameSettingsGroup>
  <GamingControls>
    <template #keyboard>
      <DesktopGameToggles :fields="toggles.keyboard" :settings="settings" @update="update" />
    </template>
    <template #controller>
      <q-select
        class="q-mt-md"
        outlined
        dense
        :model-value="settings.controllers"
        :options="[1, 2, 3, 4]"
        :label="t('desktopGame.controllers')"
        @update:model-value="update('controllers', $event)"
      />
      <DesktopGameToggles :fields="toggles.controller" :settings="settings" @update="update" />
    </template>
    <q-expansion-item icon="mdi-keyboard-f1" :label="t('desktopGame.shortcuts')">
      <div class="q-pa-md">
        <p class="text-grey-5">
          {{ t('desktopGame.chord') }}
        </p>
        <div class="row q-col-gutter-md">
          <q-select
            v-for="(code, action) in bindings"
            :key="action"
            class="col-12 col-sm-6"
            dense
            outlined
            emit-value
            map-options
            :label="t(shortcutTitles[action] || 'desktopShortcuts.' + action)"
            :options="keys"
            :model-value="code"
            @update:model-value="
              update('shortcuts', assignShortcut(settings.shortcuts, action, $event))
            "
          />
          <p>
            {{ t('desktopGame.swap') }}
          </p>
          <q-btn
            flat
            no-caps
            icon="mdi-restore"
            :label="t('desktopGame.reset')"
            @click="update('shortcuts', {})"
          />
        </div>
        <p class="text-caption text-grey-5 q-mt-sm q-mb-none">
          {{ t('desktopGame.pointerHint') }}
        </p>
      </div>
    </q-expansion-item>
  </GamingControls>
  <p v-if="error" role="alert" class="text-red-3 q-mt-sm">{{ t('settings.gameSaveError') }}</p>
</template>
<script setup>
import { keyLabel } from 'src/features/gaming/controllers/touchActions'
import DesktopGameToggles from './DesktopGameToggles.vue'
import GamingControls from './GamingControls.vue'
import GameSettingsGroup from './GameSettingsGroup.vue'
import {
  shortcutCodes,
  resolveShortcuts,
  assignShortcut,
} from 'src/features/gaming/controllers/gameShortcuts'
import { computed } from 'vue'
import HeroPreviewRate from './HeroPreviewRate.vue'
import { useGameDevicePreferences } from './useGameDevicePreferences'
import { useI18n } from 'vue-i18n'
import {
  gameResolutionOptions,
  pacingModes,
  displaySize,
  h264Size,
  streamSize,
  videoRate,
} from 'src/features/gaming/sessions/gamePreferences'
const { t } = useI18n()
const { network, settings, update, reset: resetFields, error } = useGameDevicePreferences('default')
function reset() {
  resetFields([
    ...fields.value.map(([key]) => key),
    ...Object.values(toggles)
      .flat()
      .map(([key]) => key),
    'controllers',
    'heroFps',
    'bitrate',
    'networkProfiles',
    'shortcuts',
  ])
}
const size = computed(() => streamSize(settings.value, displaySize()))
const h264 = computed(() => h264Size(size.value))
const rate = computed(() => videoRate(settings.value, size.value) / 1000)
const opt = (value, label) => ({ value, label })
const fields = computed(() => [
  [
    'framePacing',
    t('playPage.framePacing'),
    pacingModes.map((value) => opt(value, t('playPage.pacingModes.' + value))),
  ],
  ['resolution', t('playPage.gameResolution'), gameResolutionOptions(t, { desktop: true })],
  ['fps', t('playPage.fpsCap'), [30, 40, 50, 60, 90, 120].map((v) => opt(v, v + ' FPS'))],
  [
    'codec',
    'Codec',
    [
      opt('auto', 'Auto'),
      opt('h264', 'H.264'),
      opt('hevc', 'HEVC / H.265'),
      opt('av1', 'AV1'),
      opt('hevc444', 'HEVC 4:4:4'),
    ],
  ],
  [
    'decoder',
    'Decoder',
    [opt('auto', 'Auto'), opt('hardware', 'Hardware'), opt('software', 'Software')],
  ],
  ['latency', t('desktopGame.latency'), [10, 20, 35, 50, 75, 100].map((v) => opt(v, v + ' ms'))],
  [
    'packetSize',
    t('desktopGame.packetSize'),
    [900, 1100, 1200, 1300, 1400].map((v) => opt(v, v + ' B')),
  ],
  ['audioChannels', t('player.audio'), [opt(2, 'Stereo'), opt(6, '5.1'), opt(8, '7.1')]],
])
function selectedLabel(key) {
  const options = fields.value.find(([field]) => field === key)?.[2]
  return options?.find((opt) => opt.value === settings.value[key])?.label
}
const groups = computed(() => [
  {
    key: 'quality',
    icon: 'mdi-monitor',
    label: t('settings.gameQuality'),
    summary: [
      selectedLabel('resolution'),
      selectedLabel('fps'),
      settings.value.bitrate ? rate.value + ' Mbit/s' : t('settings.gameAutoRate'),
    ].join(' · '),
    fields: ['resolution', 'fps', 'codec', 'decoder', 'latency', 'packetSize'],
  },
  {
    key: 'display',
    icon: 'mdi-monitor-screenshot',
    label: t('settings.gameDisplay'),
    summary: [
      selectedLabel('framePacing'),
      settings.value.fullscreen && t('playPage.gameFullscreen'),
      settings.value.vsync && t('desktopGame.vsync'),
    ]
      .filter(Boolean)
      .join(' · '),
    fields: ['framePacing'],
  },
  {
    key: 'audio',
    icon: 'mdi-volume-high',
    label: t('player.audio'),
    summary: selectedLabel('audioChannels'),
    fields: ['audioChannels'],
  },
])
const toggles = {
  quality: [
    ['adaptive', 'playPage.adaptive'],
    ['warnings', 'playPage.streamWarnings'],
  ],
  display: [
    ['fullscreen', 'playPage.gameFullscreen'],
    ['vsync', 'desktopGame.vsync'],
    ['linear', 'desktopGame.linear'],
    ['stats', 'desktopGame.stats'],
    ['keepAwake', 'desktopGame.keepAwake'],
  ],
  audio: [['muteUnfocused', 'desktopGame.muteUnfocused']],
  keyboard: [
    ['relative', 'playPage.inputrelative'],
    ['swapMouse', 'playPage.inputswapMouse'],
    ['reverseScroll', 'playPage.inputreverseScroll'],
    ['grabKeyboard', 'desktopGame.grabKeyboard'],
  ],
  controller: [
    ['rumble', 'settings.padRumble'],
    ['swapFace', 'playPage.inputswapFace'],
    ['backgroundPad', 'desktopGame.backgroundPad'],
  ],
}
const shortcutTitles = {
  picker: 'playPage.gameVideo',
  mixer: 'audioPlayer.volume',
  fullscreen: 'playPage.gameFullscreen',
  previous: 'player.previousEpisode',
  next: 'player.nextEpisode',
  broadcast: 'playPage.nativeGame.buttons.broadcast',
  exit: 'playPage.nativeGame.buttons.leave',
}
const keys = shortcutCodes.map((value) => ({ value, label: keyLabel(value) }))
const bindings = computed(() => resolveShortcuts(settings.value.shortcuts).bindings)
</script>

<style scoped>
.desktop-fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr));
  gap: 14px;
}
</style>
