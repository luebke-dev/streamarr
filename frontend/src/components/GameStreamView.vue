<template>
  <div class="game-stream-wrapper" :class="{ handheld: touchDevice }">
    <!-- Loading / Launching -->
    <div v-if="!streaming && status !== 'error'" class="flex flex-center loading-container">
      <div class="text-center">
        <q-spinner-dots size="56px" color="primary" class="q-mb-md" />
        <div class="text-body1 text-grey-3">
          {{
            status === 'reconnecting'
              ? $t('playPage.gameReconnecting')
              : statusText || $t('playPage.launchingGame')
          }}
        </div>
        <q-btn flat color="grey-6" :label="$t('playPage.cancel')" @click="onBack" class="q-mt-xl" />
      </div>
    </div>

    <!-- Stream View -->
    <div v-show="streaming && status !== 'error'" ref="streamContainerRef" class="stream-container">
      <!-- The transparent Android video still participates in hit testing. Paint controls last. -->
      <video ref="videoRef" autoplay playsinline muted class="stream-video" />
      <TouchGamepad
        v-if="
          streaming &&
          status !== 'error' &&
          touchDevice &&
          controls.touchMode === 'pad' &&
          !keyboard &&
          !controllerConnected
        "
        :style="{
          opacity: controls.touchOpacity / 100,
          '--pad-scale': controls.touchScale / 100,
          '--pad-inset': controls.touchInset + 'px',
        }"
        @input="stream.touchGamepad"
      />
      <TouchTrackpad
        v-if="touchDevice && controls.touchMode === 'mouse' && streaming"
        :speed="controls.mouseSpeed"
        @move="stream.moveMouse"
        @button="stream.mouseButton"
      />
      <TouchKeyboard v-if="keyboard && streaming" @key="stream.key" @close="keyboard = false" />
      <div v-if="settingsOpen && toolbarVisible" class="pad-options">
        <label v-for="field in fields" :key="field.key"
          >{{ $t('playPage.' + field.key) }} · {{ controls[field.key] }}
          <input
            type="range"
            :min="field.min"
            :max="field.max"
            :step="field.step || 1"
            v-model.number="controls[field.key]"
          />
        </label>
      </div>
      <q-btn
        v-if="touchDevice"
        class="toolbar-handle"
        round
        dense
        :aria-label="$t('playPage.gameToolbar')"
        :aria-expanded="toolbarVisible"
        :icon="toolbarVisible ? 'mdi-chevron-up' : 'mdi-dots-horizontal'"
        @click="toolbarVisible = !toolbarVisible"
      />
      <GameVideo v-if="android && status !== 'error'" ref="gameVideo" />
      <!-- Toolbar (Ctrl+M) -->
      <div
        class="stream-toolbar"
        :class="{ visible: toolbarVisible, mobile: touchDevice }"
        :inert="!toolbarVisible"
      >
        <q-btn v-if="android" flat dense size="sm" icon="mdi-picture-in-picture-bottom-right"
          :aria-label="$t('playPage.gameVideo')" @click="gameVideo?.toggle(); toolbarVisible = false" />
        <q-btn
          v-if="!immersive"
          flat
          dense
          size="sm"
          icon="mdi-fullscreen"
          :aria-label="$t('playPage.gameFullscreen')"
          tabindex="-1"
          @click="onFullscreen"
        >
          <span class="gt-md q-ml-xs">{{ $t('playPage.gameFullscreen') }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gameFullscreen') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          dense
          size="sm"
          icon="mdi-fit-to-screen-outline"
          :aria-label="$t('playPage.gameMatchResolution')"
          tabindex="-1"
          @click="onMatchResolution"
        >
          <span class="gt-md q-ml-xs">{{ $t('playPage.gameMatchResolution') }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gameMatchResolution') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          dense
          size="sm"
          v-if="!touchDevice"
          icon="mdi-mouse"
          tabindex="-1"
          @click="stream.togglePointerLock()"
        >
          <span class="gt-md q-ml-xs">{{ $t('playPage.gamePointerLock') }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gamePointerLock') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          dense
          size="sm"
          :aria-label="$t('playPage.gameDebug')"
          :icon="showDebug ? 'mdi-bug-check' : 'mdi-bug'"
          tabindex="-1"
          @click="showDebug = !showDebug"
        >
          <span class="gt-md q-ml-xs">{{ $t('playPage.gameDebug') }}</span>
        </q-btn>
        <q-btn
          v-if="touchDevice"
          flat
          dense
          :disable="controllerConnected"
          :aria-label="$t('playPage.gameTouch')"
          :aria-pressed="controls.touchMode === 'pad' && !keyboard && !controllerConnected"
          :color="
            controls.touchMode === 'pad' && !keyboard && !controllerConnected
              ? 'primary'
              : undefined
          "
          :icon="controllerConnected ? 'mdi-gamepad-variant' : 'mdi-gesture-tap'"
          @click="chooseMode('pad')"
        />
        <template v-if="touchDevice">
          <q-btn
            v-for="tool in tools"
            :key="tool.icon"
            flat
            dense
            :icon="tool.icon"
            :aria-label="$t('playPage.' + tool.label)"
            :aria-pressed="tool.active"
            :color="tool.active ? 'primary' : undefined"
            @click="tool.run"
            ><q-tooltip>{{ $t('playPage.' + tool.label) }}</q-tooltip></q-btn
          >
          <span v-if="stats?.rtt > 0" class="quality" :class="{ slow: stats.rtt > 80 }"
            >{{ stats.rtt }} ms</span
          >
        </template>
        <span v-if="!touchDevice" class="stats-text text-caption text-grey-5 q-ml-sm">
          {{ stats.mbps }} Mbps | {{ stats.fps }} fps | {{ stats.rtt }}ms
        </span>
        <q-space />
        <q-btn
          flat
          dense
          size="sm"
          icon="mdi-close"
          :aria-label="$t('playPage.gameDisconnect')"
          color="negative"
          tabindex="-1"
          @click="onDisconnect"
        >
          <span class="gt-md q-ml-xs">{{ $t('playPage.gameDisconnect') }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gameDisconnect') }}</q-tooltip>
        </q-btn>
      </div>
      <!-- Debug overlay -->
      <div v-if="showDebug" class="debug-overlay">
        <div class="debug-title">{{ $t('playPage.gameDebugTitle') }}</div>
        <div>{{ $t('playPage.gameResolution') }}: {{ stats.resolution }}</div>
        <div>{{ $t('playPage.gameCodec') }}: {{ stats.codec }} {{ stats.decoder }}</div>
        <div>FPS: {{ stats.fps }}</div>
        <div>{{ $t('playPage.gameBitrate') }}: {{ stats.mbps }} Mbps</div>
        <div>RTT: {{ stats.rtt }}ms</div>
        <div>{{ $t('playPage.gameJitter') }}: {{ stats.jitter }}ms</div>
        <div>{{ $t('playPage.gameDecode') }}: {{ stats.decodeTime }}ms/frame</div>
        <div>{{ $t('playPage.gamePacketsLost') }}: {{ stats.packetsLost }}</div>
        <div>{{ $t('playPage.gameFramesDecoded') }}: {{ stats.frames }}</div>
        <div>
          {{ $t('playPage.gameController') }}:
          {{
            controllerConnected
              ? controllerName || $t('playPage.gameControllerConnected')
              : $t('playPage.gameControllerNone')
          }}
        </div>
      </div>
    </div>

    <!-- Error -->
    <div v-if="status === 'error'" class="flex flex-center loading-container">
      <div class="text-center">
        <q-icon name="mdi-alert-circle" size="80px" color="negative" />
        <div class="text-h5 text-white q-mt-lg">{{ $t('playPage.error') }}</div>
        <div class="text-body1 text-grey-4 q-mt-sm q-mb-lg">{{ statusText }}</div>
        <div class="q-gutter-sm">
          <q-btn color="primary" :label="$t('playPage.retry')" @click="$emit('retry')" />
          <q-btn color="grey-7" :label="$t('playPage.goBack')" outline @click="onBack" />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import TouchKeyboard from './TouchKeyboard.vue'
import TouchTrackpad from './TouchTrackpad.vue'
import TouchGamepad from './TouchGamepad.vue'
import { computed, ref, onMounted, onBeforeUnmount, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { isAndroidApp } from 'src/utils/desktopPlatform'
import { setAndroidGameMode } from 'src/services/nativePlayerCapacitor'
import { useLightraysStreaming } from 'src/composables/useLightraysStreaming'
import { stopGameSession, renewGameTicket } from 'src/services/lightraysService'
import { logger } from 'src/utils/logger'

import { hasTouchGameControls, readPreferences, writePreferences } from 'src/utils/gamePreferences'

import GameVideo from './GameVideo.vue'
const gameVideo = ref(null)
const android = isAndroidApp()
const immersive = ref(false)
const touchDevice = hasTouchGameControls()
const controls = ref(readPreferences())
const keyboard = ref(false)
const settingsOpen = ref(false)
const fields = [
  { key: 'touchScale', min: 65, max: 100 },
  { key: 'touchOpacity', min: 20, max: 100 },
  { key: 'touchInset', min: 0, max: 64 },
  { key: 'mouseSpeed', min: 0.5, max: 3, step: 0.1 },
]
watch(
  controls,
  (value) =>
    writePreferences({
      ...readPreferences(),
      ...Object.fromEntries(['touchMode', ...fields.map((f) => f.key)].map((k) => [k, value[k]])),
    }),
  { deep: true },
)
function chooseMode(mode) {
  controls.value.touchMode = !keyboard.value && controls.value.touchMode === mode ? 'off' : mode
  keyboard.value = settingsOpen.value = false
}
const tools = computed(() => [
  {
    icon: 'mdi-mouse',
    label: 'gameTrackpad',
    active: controls.value.touchMode === 'mouse',
    run: () => chooseMode('mouse'),
  },
  {
    icon: 'mdi-keyboard',
    label: 'gameKeyboard',
    active: keyboard.value,
    run: () => {
      settingsOpen.value = false
      keyboard.value = !keyboard.value
    },
  },
  {
    icon: 'mdi-tune',
    label: 'gameOptions',
    active: settingsOpen.value,
    run: () => {
      keyboard.value = false
      settingsOpen.value = !settingsOpen.value
    },
  },
])
const showDebug = ref(false)

const props = defineProps({
  sessionId: { type: String, required: true },
  wsTicket: { type: String, default: '' },
  websocketUrl: { type: String, default: '' },
  iceServers: { type: Array, default: () => [] },
  gameTitle: { type: String, default: '' },
})

const emit = defineEmits(['back', 'retry', 'disconnected'])

const stream = useLightraysStreaming({ android, renewTicket: renewGameTicket })
const { status, statusText, streaming, stats, controllerConnected, controllerName } = stream

const videoRef = ref(null)
const streamContainerRef = ref(null)
const toolbarVisible = ref(!android || !touchDevice)

// Quasar already forwards Android Back to the router. A second native listener
// would navigate twice. Let the first Back reveal the hidden game toolbar.
onBeforeRouteLeave(() => {
  if (gameVideo.value?.visible && !stopRequested) {
    gameVideo.value.close()
    return false
  }
  if ((keyboard.value || settingsOpen.value) && streaming.value && !stopRequested) {
    keyboard.value = settingsOpen.value = false
    return false
  }
  if (
    android &&
    status.value !== 'error' &&
    streaming.value &&
    !toolbarVisible.value &&
    !stopRequested
  ) {
    toolbarVisible.value = true
    return false
  }
})

onMounted(async () => {
  window.addEventListener('keydown', onKeyDown, true)
  if (android) {
    immersive.value = await setAndroidGameMode(true)
    if (stopRequested) return
  }
  // Both elements use v-show and are already mounted. Bind before the first track arrives.
  stream.bindInput(videoRef.value, streamContainerRef.value)
  stream.connectWebSocket(props.sessionId, props.wsTicket, props.iceServers, props.websocketUrl)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeyDown, true)
  if (android) {
    setAndroidGameMode(false)
    stopRemoteSession()
  }
  stream.stopStream()
})

watch(toolbarVisible, (visible) => {
  if (!visible) settingsOpen.value = false
})
watch(status, (next) => {
  if (next === 'error') {
    stream.stopStream(true)
    if (android) setAndroidGameMode(false)
  }
})

function onKeyDown(e) {
  if (e.ctrlKey && e.key === 'm') {
    e.preventDefault()
    e.stopPropagation()
    toolbarVisible.value = !toolbarVisible.value
  }
}

function onFullscreen() {
  stream.toggleFullscreen()
  document.activeElement?.blur()
  toolbarVisible.value = false
}

// Deliberate resolution re-match: streams normally keep their launch
// resolution and the video scales client-side (instant). This asks the
// server to re-encode at the current window size for a crisp native frame,
// which briefly rebuilds the pipeline — hence it's user-initiated only.
function onMatchResolution() {
  stream.applyResolution()
  document.activeElement?.blur()
}

let stopRequested = false
async function stopRemoteSession() {
  if (!props.sessionId || stopRequested) return
  stopRequested = true
  try {
    await stopGameSession(props.sessionId)
  } catch (e) {
    logger.debug('Failed to stop Lightrays session', e)
  }
}

async function onBack() {
  await stopRemoteSession()
  emit('back')
}

async function onDisconnect() {
  await stopRemoteSession()
  stream.stopStream()
  emit('disconnected')
}
</script>

<style lang="scss" scoped>
.game-stream-wrapper {
  width: 100%;
  height: 100%;
  background: #000;
}

.game-stream-wrapper.handheld {
  position: fixed;
  inset: 0;
  z-index: 2100;
  .stream-container {
    height: 100%;
  }
}
.loading-container {
  width: 100%;
  height: 100vh;
  background: rgba(0, 0, 0, 0.95);
}

.stream-container {
  position: relative;
  container-type: size;
  width: 100%;
  height: calc(100dvh - 50px); // subtract q-header height
  background: #000;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;

  &:fullscreen,
  &:-webkit-full-screen {
    width: 100vw;
    height: 100vh;
  }
}

.stream-video {
  width: 100%;
  height: 100%;
  object-fit: contain;
  cursor: none;
}

.debug-overlay {
  position: absolute;
  top: 48px;
  right: 12px;
  background: rgba(0, 0, 0, 0.85);
  color: #0f0;
  font-family: 'Courier New', monospace;
  font-size: 12px;
  padding: 10px 14px;
  border-radius: 6px;
  border: 1px solid rgba(0, 255, 0, 0.3);
  z-index: 20;
  pointer-events: none;
  line-height: 1.6;

  .debug-title {
    font-weight: bold;
    color: #0ff;
    margin-bottom: 4px;
    font-size: 13px;
  }
}

.toolbar-handle {
  position: absolute;
  right: max(8px, env(safe-area-inset-right));
  top: max(6px, env(safe-area-inset-top));
  z-index: 15;
  color: white;
  background: #08132999;
}
.quality {
  color: #8ce5b5;
  font-size: 12px;
}
.slow {
  color: #ffb56a;
}
.pad-options {
  position: absolute;
  z-index: 11;
  top: 52px;
  left: 50%;
  transform: translateX(-50%);
  background: #101a29ee;
  color: white;
  border-radius: 12px;
  padding: 12px;
  width: min(360px, 92vw);
  max-height: 70dvh;
  overflow: auto;
  input {
    display: block;
    width: 100%;
    margin: 8px 0;
  }
}
.stream-toolbar.mobile {
  max-width: calc(100% - 104px);
  overflow-x: auto;
  .q-btn {
    flex-shrink: 0;
  }
  top: env(safe-area-inset-top);
  padding: 2px 6px;
  gap: 2px;
  .q-btn {
    min-width: 40px;
    min-height: 40px;
    font-size: 15px;
  }
}
.stream-toolbar {
  position: absolute;
  top: 0;
  left: 50%;
  transform: translateX(-50%);
  background: rgba(22, 27, 34, 0.92);
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-top: none;
  border-radius: 0 0 8px 8px;
  padding: 4px 16px;
  display: flex;
  gap: 8px;
  align-items: center;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.2s;
  z-index: 10;
  white-space: nowrap;

  &.visible {
    opacity: 1;
    pointer-events: auto;
  }
}

.stats-text {
  font-size: 11px;
}
</style>
