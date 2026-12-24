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
            {{
              label(
                'Änderungen gelten ab dem nächsten Spielstart.',
                'Changes apply on the next launch.',
              )
            }}
          </p>
          <q-btn-toggle
            v-model="network"
            no-caps
            unelevated
            spread
            class="q-mb-sm"
            :aria-label="t('settings.gameNetwork')"
            :options="[
              { value: 'default', label: label('Standard', 'Default') },
              { value: 'ethernet', label: 'LAN' },
              { value: 'wifi', label: 'Wi-Fi' },
              { value: 'cellular', label: t('playPage.cellular') },
            ]"
          />
          <div v-if="network !== 'default'" class="text-caption q-mb-sm">
            {{
              label(
                'Bildrate, Bitrate und adaptive Qualität wechseln mit dem Netzwerk. Alle anderen Einstellungen gelten für jedes Profil.',
                'Frame rate, bitrate and adaptive quality follow the network. All other settings apply to every profile.',
              )
            }}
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
          <div class="q-mt-md row items-center">
            <q-toggle
              :model-value="!settings.bitrate"
              @update:model-value="update('bitrate', $event ? 0 : rate)"
              :label="label('Automatische Bitrate', 'Automatic bitrate')"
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
            {{
              label(
                `Mit H.264 sendet Coordinator ${h264.width} × ${h264.height}. Für die volle Breite muss der Host HEVC oder AV1 unterstützen.`,
                `With H.264, Coordinator streams at ${h264.width} × ${h264.height}. Full width requires HEVC or AV1 support on the host.`,
              )
            }}
          </q-banner>
          <q-banner
            v-if="settings.codec === 'hevc444'"
            class="q-mt-sm text-orange-3 bg-transparent"
            rounded
          >
            {{
              label(
                '4:4:4 erhält feine Farbkanten und nutzt den Softwaredecoder. Bei Rucklern die Bildrate oder Auflösung reduzieren.',
                '4:4:4 preserves fine color detail and uses software decoding. Reduce frame rate or resolution if playback stutters.',
              )
            }}
          </q-banner>
        </template>
        <div class="desktop-switches q-mt-sm">
          <q-toggle
            v-for="[key, de, en] in toggles[group.key]"
            :key="key"
            :model-value="settings[key]"
            @update:model-value="update(key, $event)"
            :label="label(de, en)"
          />
        </div>
      </div>
    </q-expansion-item>
  </GameSettingsGroup>
  <GamingControls>
    <template #keyboard>
      <div class="desktop-switches q-mt-sm">
        <q-toggle
          v-for="[key, de, en] in toggles['keyboard']"
          :key="key"
          :model-value="settings[key]"
          @update:model-value="update(key, $event)"
          :label="label(de, en)"
        />
      </div>
    </template>
    <template #controller>
      <q-select
        class="q-mt-md"
        outlined
        dense
        :model-value="settings.controllers"
        :options="[1, 2, 3, 4]"
        :label="label('Controller für PC-Spiele', 'Controllers for PC games')"
        @update:model-value="update('controllers', $event)"
      />
      <div class="desktop-switches q-mt-sm">
        <q-toggle
          v-for="[key, de, en] in toggles['controller']"
          :key="key"
          :model-value="settings[key]"
          @update:model-value="update(key, $event)"
          :label="label(de, en)"
        />
      </div>
    </template>
    <q-expansion-item
      icon="mdi-keyboard-f1"
      :label="label('Tastenkürzel im Spiel', 'In-game shortcuts')"
    >
      <div class="q-pa-md">
        <p class="text-grey-5">
          {{ label('Strg + Alt + Umschalt zusammen mit', 'Use Ctrl + Alt + Shift with') }}
        </p>
        <div class="row q-col-gutter-md">
          <q-select
            v-for="[action, , de, en] in gameShortcuts"
            :key="action"
            class="col-12 col-sm-6"
            dense
            outlined
            emit-value
            map-options
            :label="label(de, en)"
            :options="keys"
            :model-value="bindings[action]"
            @update:model-value="
              update('shortcuts', assignShortcut(settings.shortcuts, action, $event))
            "
          />
          <p>
            {{
              label(
                'Belegte Tasten werden getauscht. F11 bleibt Vollbild.',
                'Assigned keys swap places. F11 always toggles fullscreen.',
              )
            }}
          </p>
          <q-btn
            flat
            no-caps
            icon="mdi-restore"
            :label="label('Kürzel zurücksetzen', 'Reset shortcuts')"
            @click="update('shortcuts', {})"
          />
        </div>
        <p class="text-caption text-grey-5 q-mt-sm q-mb-none">
          {{
            label(
              '„Controller als Maus“ über das Pfeilsymbol in der Spielleiste umschalten. Die Menütaste bleibt im Spiel verfügbar.',
              'Toggle controller mouse mode with the pointer icon in the game toolbar. Start stays available in the game.',
            )
          }}
        </p>
      </div>
    </q-expansion-item>
  </GamingControls>
  <p v-if="error" role="alert" class="text-red-3 q-mt-sm">{{ t('settings.gameSaveError') }}</p>
</template>
<script setup>
import GamingControls from './GamingControls.vue'
import GameSettingsGroup from './GameSettingsGroup.vue'
import {
  gameShortcuts,
  shortcutCodes,
  shortcutMap,
  assignShortcut,
} from 'src/features/gaming/controllers/gameShortcuts'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  defaults,
  gameProfile,
  gameResolutionOptions,
  gameProfilePatch,
  pacingModes,
  displaySize,
  h264Size,
  readPreferences,
  streamSize,
  videoRate,
  writePreferences,
} from 'src/features/gaming/sessions/gamePreferences'
const { locale, t } = useI18n()
const label = (de, en) => (locale.value.startsWith('de') ? de : en)
const preferences = ref(readPreferences())
const network = ref('default')
const settings = computed(() =>
  network.value === 'default'
    ? preferences.value
    : { ...preferences.value, ...gameProfile(preferences.value, network.value) },
)
function update(key, value) {
  if (network.value !== 'default' && ['fps', 'bitrate', 'adaptive'].includes(key)) {
    Object.assign(
      preferences.value,
      gameProfilePatch(preferences.value, network.value, {
        ...gameProfile(preferences.value, network.value),
        [key]: value,
      }),
    )
  } else preferences.value[key] = value
}
const error = ref(false)
const reset = () => {
  preferences.value = { ...defaults }
}
watch(
  preferences,
  (value) => {
    try {
      const { mouseSpeed, deadzone, touchProfiles, gameQuality } = readPreferences()
      writePreferences({ ...value, mouseSpeed, deadzone, touchProfiles, gameQuality })
      error.value = false
    } catch {
      error.value = true
    }
  },
  { deep: true },
)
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
  ['resolution', label('Auflösung', 'Resolution'), gameResolutionOptions(t, { desktop: true })],
  [
    'fps',
    label('Bildrate', 'Frame rate'),
    [30, 40, 50, 60, 90, 120].map((v) => opt(v, v + ' FPS')),
  ],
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
  [
    'latency',
    label('Netzwerkpuffer', 'Network buffer'),
    [10, 20, 35, 50, 75, 100].map((v) => opt(v, v + ' ms')),
  ],
  [
    'packetSize',
    label('RTP-Paketgröße', 'RTP packet size'),
    [900, 1100, 1200, 1300, 1400].map((v) => opt(v, v + ' B')),
  ],
  ['audioChannels', 'Audio', [opt(2, 'Stereo'), opt(6, '5.1'), opt(8, '7.1')]],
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
      settings.value.fullscreen && label('Vollbild', 'Fullscreen'),
      settings.value.vsync && 'VSync',
    ]
      .filter(Boolean)
      .join(' · '),
    fields: ['framePacing'],
  },
  {
    key: 'audio',
    icon: 'mdi-volume-high',
    label: label('Ton', 'Audio'),
    summary: selectedLabel('audioChannels'),
    fields: ['audioChannels'],
  },
])
const toggles = {
  quality: [
    ['adaptive', 'Adaptive Qualität', 'Adaptive quality'],
    ['warnings', 'Verbindungswarnungen', 'Connection warnings'],
  ],
  display: [
    ['fullscreen', 'Vollbild', 'Fullscreen'],
    ['vsync', 'VSync', 'VSync'],
    ['linear', 'Lineare Skalierung', 'Linear scaling'],
    ['stats', 'Leistungsanzeige', 'Statistics overlay'],
    ['keepAwake', 'Bildschirm wach halten', 'Keep display awake'],
  ],
  audio: [['muteUnfocused', 'Ton bei Fokusverlust aus', 'Mute on focus loss']],
  keyboard: [
    ['relative', 'Relative Maus für Spiele', 'Relative gaming mouse'],
    ['swapMouse', 'Maustasten tauschen', 'Swap mouse buttons'],
    ['reverseScroll', 'Scrollrichtung umkehren', 'Reverse scrolling'],
    ['grabKeyboard', 'Systemtasten einfangen', 'Capture system keys'],
  ],
  controller: [
    ['rumble', 'Controller-Vibration', 'Controller vibration'],
    ['swapFace', 'A/B und X/Y tauschen', 'Swap A/B and X/Y'],
    ['backgroundPad', 'Controller bei Fokusverlust aktiv', 'Background controller input'],
  ],
}
const keys = shortcutCodes.map((value) => ({ value, label: value.replace(/^(Key|Digit)/, '') }))
const bindings = computed(() =>
  Object.fromEntries(Object.entries(shortcutMap(settings.value.shortcuts)).map(([k, v]) => [v, k])),
)
</script>

<style scoped>
.desktop-fields,
.desktop-switches {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr));
  gap: 14px;
}
.desktop-switches {
  grid-template-columns: repeat(auto-fill, minmax(min(260px, 100%), 1fr));
  gap: 2px 16px;
}
</style>
