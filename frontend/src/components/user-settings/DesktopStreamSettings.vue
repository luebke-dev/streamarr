<template>
  <div class="q-mt-lg">
    <q-separator class="q-my-md" />
    <div class="row items-center">
      <div class="text-h6">
        {{ label('Spielstream auf diesem Gerät', 'Game streaming on this device') }}
      </div>
      <q-space />
      <q-btn
        flat
        no-caps
        icon="mdi-restore"
        :label="label('Zurücksetzen', 'Reset')"
        @click="reset"
      />
    </div>
    <p class="text-caption">
      {{
        label('Änderungen gelten ab dem nächsten Spielstart.', 'Changes apply on the next launch.')
      }}
    </p>
    <q-btn-toggle
      v-model="network"
      no-caps
      flat
      class="q-mb-sm"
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
    <div class="row q-col-gutter-md">
      <div v-for="[key, title, choices] in fields" :key="key" class="col-12 col-sm-6 col-lg-4">
        <q-select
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
    </div>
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
      :min="1"
      :max="150"
      label
    />
    <q-banner v-if="size.width > h264.width" class="bg-orange-2 text-black" rounded>
      {{
        label(
          `Mit H.264 sendet LightRays ${h264.width} × ${h264.height}. Für die volle Breite muss der Host HEVC oder AV1 unterstützen.`,
          `With H.264, LightRays streams at ${h264.width} × ${h264.height}. Full width requires HEVC or AV1 support on the host.`,
        )
      }}
    </q-banner>
    <q-banner v-if="settings.codec === 'hevc444'" class="bg-orange-2 text-black" rounded>
      {{
        label(
          '4:4:4 erhält feine Farbkanten und nutzt den Softwaredecoder. Bei Rucklern die Bildrate oder Auflösung reduzieren.',
          '4:4:4 preserves fine color detail and uses software decoding. Reduce frame rate or resolution if playback stutters.',
        )
      }}
    </q-banner>
    <div class="row q-mt-sm">
      <q-toggle
        v-for="[key, de, en] in toggles"
        :key="key"
        :model-value="settings[key]"
        @update:model-value="update(key, $event)"
        class="col-12 col-sm-6"
        :label="label(de, en)"
      />
    </div>
    <BroadcastInputs />
    <q-expansion-item
      icon="mdi-keyboard"
      :label="label('Tastenkürzel im Spiel', 'In-game shortcuts')"
    >
      <p class="q-pa-sm">
        {{ label('Strg + Alt + Umschalt zusammen mit', 'Use Ctrl + Alt + Shift with') }}
      </p>
      <div class="row q-col-gutter-sm q-px-md">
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
      <p class="q-pa-md">
        {{
          label(
            '„Controller als Maus“ über das Pfeilsymbol in der Spielleiste umschalten. Die Menütaste bleibt im Spiel verfügbar.',
            'Toggle controller mouse mode with the pointer icon in the game toolbar. Start stays available in the game.',
          )
        }}
      </p>
    </q-expansion-item>
    <p v-if="error" role="alert">
      {{ label('Einstellungen konnten nicht gespeichert werden.', 'Unable to save settings.') }}
    </p>
  </div>
</template>
<script setup>
import BroadcastInputs from './BroadcastInputs.vue'
import { gameShortcuts, shortcutCodes, shortcutMap, assignShortcut } from 'src/utils/gameShortcuts'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  defaults,
  gameProfile,
  gameProfilePatch,
  pacingModes,
  displaySize,
  h264Size,
  readPreferences,
  streamSize,
  videoRate,
  writePreferences,
} from 'src/utils/gamePreferences'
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
      const { mouseSpeed, deadzone, touchProfiles } = readPreferences()
      writePreferences({ ...value, mouseSpeed, deadzone, touchProfiles })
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
  [
    'resolution',
    label('Auflösung', 'Resolution'),
    [
      opt('auto', label('Bildschirm', 'Display')),
      ...[
        '1280x720',
        '1920x1080',
        '2560x1440',
        '2560x1600',
        '3440x1440',
        '3840x2160',
        '5120x1440',
      ].map((x) => opt(x, x.replace('x', ' × '))),
    ],
  ],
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
  ['controllers', label('Controller für PC-Spiele', 'Controllers for PC games'), [1, 2, 3, 4]],
])
const toggles = [
  ['fullscreen', 'Vollbild', 'Fullscreen'],
  ['vsync', 'VSync', 'VSync'],
  ['adaptive', 'Adaptive Qualität', 'Adaptive quality'],
  ['linear', 'Lineare Skalierung', 'Linear scaling'],
  ['stats', 'Leistungsanzeige', 'Statistics overlay'],
  ['warnings', 'Verbindungswarnungen', 'Connection warnings'],
  ['relative', 'Relative Maus für Spiele', 'Relative gaming mouse'],
  ['swapMouse', 'Maustasten tauschen', 'Swap mouse buttons'],
  ['reverseScroll', 'Scrollrichtung umkehren', 'Reverse scrolling'],
  ['grabKeyboard', 'Systemtasten einfangen', 'Capture system keys'],
  ['rumble', 'Controller-Vibration', 'Controller vibration'],
  ['swapFace', 'A/B und X/Y tauschen', 'Swap A/B and X/Y'],
  ['backgroundPad', 'Controller bei Fokusverlust aktiv', 'Background controller input'],
  ['muteUnfocused', 'Ton bei Fokusverlust aus', 'Mute on focus loss'],
  ['keepAwake', 'Bildschirm wach halten', 'Keep display awake'],
]
const keys = shortcutCodes.map((value) => ({ value, label: value.replace(/^(Key|Digit)/, '') }))
const bindings = computed(() =>
  Object.fromEntries(Object.entries(shortcutMap(settings.value.shortcuts)).map(([k, v]) => [v, k])),
)
</script>
