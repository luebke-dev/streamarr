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
    <div
      v-show="streaming && status !== 'error'"
      ref="streamContainerRef"
      class="stream-container"
      :class="{ editing }"
      @pointerdown.capture="intercept"
      @pointermove.capture="intercept"
      @pointerup.capture="intercept"
      @pointercancel.capture="intercept"
      @lostpointercapture.capture="intercept"
      @click.capture="intercept"
    >
      <div v-if="editing" class="layout-tools" :class="{ low: lowerTools }">
        <q-btn
          flat
          dense
          icon="mdi-swap-vertical"
          :aria-label="$t('playPage.moveTools')"
          @click="lowerTools = !lowerTools"
        />
        <q-btn
          v-for="tab in layoutTabs"
          :key="tab.key"
          flat
          dense
          :icon="tab.icon"
          :aria-label="$t('playPage.' + tab.label)"
          :aria-pressed="page === tab.key"
          @click="page = tab.key"
        />
        <q-btn
          flat
          dense
          icon="mdi-restore"
          :aria-label="$t('playPage.layoutReset')"
          @click="resetLayout"
        />
        <q-btn
          flat
          dense
          icon="mdi-close"
          :aria-label="$t('playPage.cancel')"
          @click="finishLayout(false)"
        />
        <q-btn
          flat
          dense
          color="positive"
          icon="mdi-check"
          :aria-label="$t('playPage.layoutSave')"
          @click="finishLayout(true)"
        />
        <label v-if="selected" class="layout-size">
          <q-icon name="mdi-resize" size="18px" />
          <input
            v-model.number="size"
            type="range"
            min="50"
            max="200"
            step="5"
            :aria-label="$t('playPage.touchScale')"
          />
          <output>{{ size }}%</output>
        </label>
        <span v-else class="layout-hint">{{ $t('playPage.layoutHint') }}</span>
      </div>
      <!-- The transparent Android video still participates in hit testing. Paint controls last. -->
      <video ref="videoRef" autoplay playsinline muted class="stream-video" />
      <TouchGamepad
        v-if="
          streaming &&
          status !== 'error' &&
          touchDevice &&
          (editing
            ? page === 'pad'
            : controls.touchMode === 'pad' && !keyboard && !controllerConnected)
        "
        :key="String(editing)"
        :lock-left="controls.lockLeft"
        :lock-right="controls.lockRight"
        :lock-radius="controls.lockRadius"
        :positions="positions"
        :style="{
          opacity: editing ? 1 : controls.touchOpacity / 100,
          '--pad-scale': controls.touchScale / 100,
          '--pad-inset': controls.touchInset + 'px',
        }"
        @input="stream.touchGamepad"
      />
      <TouchTrackpad
        v-if="
          touchDevice && streaming && (editing ? page === 'mouse' : controls.touchMode === 'mouse')
        "
        :key="'mouse' + editing"
        :positions="positions"
        :speed="controls.mouseSpeed"
        @move="stream.moveMouse"
        @button="stream.mouseButton"
      />
      <TouchKeyboard
        v-if="streaming && (editing ? page === 'keyboard' : keyboard)"
        data-move="keyboard"
        :style="gamePosition(positions.keyboard)"
        @key="stream.key"
        @close="keyboard = false"
      />
      <div v-if="settingsOpen && toolbarVisible" class="pad-options">
        <q-btn
          outline
          no-caps
          icon="mdi-cursor-move"
          class="full-width q-mb-sm"
          :label="$t('playPage.layoutEdit')"
          @click="beginEdit"
        />
        <div class="row items-center justify-between q-mb-xs">
          <strong>{{ $t('playPage.lockSticks') }}</strong>
          <q-toggle v-model="controls.lockLeft" dense :label="$t('playPage.lockLeft')" />
          <q-toggle v-model="controls.lockRight" dense :label="$t('playPage.lockRight')" />
        </div>
        <label
          v-for="field in fields"
          v-show="field.key !== 'lockRadius' || controls.lockLeft || controls.lockRight"
          :key="field.key"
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
        data-move="handle"
        :style="gamePosition(positions.handle)"
        class="toolbar-handle"
        round
        dense
        :aria-label="$t('playPage.gameToolbar')"
        :aria-expanded="toolbarVisible"
        :icon="toolbarVisible ? 'mdi-chevron-up' : 'mdi-dots-horizontal'"
        @click="toolbarVisible = !toolbarVisible"
      />
      <GameVideo
        v-if="android && status !== 'error'"
        ref="gameVideo"
        :editing="editing"
        :position="positions.video"
        :frame="positions.pip"
        @frame="updateFrame"
        :opacity="controls.touchOpacity / 100"
        :scale="controls.touchScale / 100"
      />
      <!-- Toolbar (Ctrl+M) -->
      <div
        data-move="toolbar"
        :style="gamePosition(positions.toolbar)"
        class="stream-toolbar"
        :class="{ visible: toolbarVisible, mobile: touchDevice, 'game-control-bar': touchDevice }"
        :inert="!toolbarVisible"
      >
        <q-btn
          v-if="android"
          flat
          dense
          :size="touchDevice ? '15px' : 'sm'"
          icon="mdi-picture-in-picture-bottom-right"
          :aria-label="$t('playPage.gameVideo')"
          @click="toggleGameVideo"
        />
        <q-btn
          v-if="!immersive"
          flat
          dense
          :size="touchDevice ? '15px' : 'sm'"
          icon="mdi-fullscreen"
          :aria-label="$t('playPage.gameFullscreen')"
          tabindex="-1"
          @click="onFullscreen"
        >
          <span v-if="!touchDevice" class="gt-md q-ml-xs">{{ $t('playPage.gameFullscreen') }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gameFullscreen') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          dense
          :size="touchDevice ? '15px' : 'sm'"
          icon="mdi-fit-to-screen-outline"
          :aria-label="$t('playPage.gameMatchResolution')"
          tabindex="-1"
          @click="onMatchResolution"
        >
          <span v-if="!touchDevice" class="gt-md q-ml-xs">{{
            $t('playPage.gameMatchResolution')
          }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gameMatchResolution') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          dense
          :size="touchDevice ? '15px' : 'sm'"
          v-if="!touchDevice"
          icon="mdi-mouse"
          tabindex="-1"
          @click="stream.togglePointerLock()"
        >
          <span v-if="!touchDevice" class="gt-md q-ml-xs">{{
            $t('playPage.gamePointerLock')
          }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gamePointerLock') }}</q-tooltip>
        </q-btn>
        <q-btn
          flat
          dense
          :size="touchDevice ? '15px' : 'sm'"
          :aria-label="$t('playPage.gameDebug')"
          :aria-pressed="showDebug"
          :icon="showDebug ? 'mdi-bug-check' : 'mdi-bug'"
          tabindex="-1"
          @click="showDebug = !showDebug"
        >
          <span v-if="!touchDevice" class="gt-md q-ml-xs">{{ $t('playPage.gameDebug') }}</span>
        </q-btn>
        <span v-if="touchDevice" class="tool-divider" aria-hidden="true" />
        <q-btn
          v-if="touchDevice"
          flat
          dense
          :disable="controllerConnected"
          :aria-label="$t('playPage.gameTouch')"
          :aria-pressed="controls.touchMode === 'pad' && !keyboard && !controllerConnected"
          :icon="controllerConnected ? 'mdi-gamepad-variant' : 'mdi-gamepad-variant-outline'"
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
            @click="tool.run"
            ><q-tooltip>{{ $t('playPage.' + tool.label) }}</q-tooltip></q-btn
          >
          <span class="tool-divider" aria-hidden="true" />
          <span v-if="stats?.rtt > 0" class="quality" :class="{ slow: stats.rtt > 80 }"
            ><q-icon name="mdi-signal" size="15px" />{{ stats.rtt }} ms</span
          >
        </template>
        <span v-if="!touchDevice" class="stats-text text-caption text-grey-5 q-ml-sm">
          {{ stats.mbps }} Mbps | {{ stats.fps }} fps | {{ stats.rtt }}ms
        </span>
        <q-space v-if="!touchDevice" />
        <q-btn
          flat
          dense
          :size="touchDevice ? '15px' : 'sm'"
          icon="mdi-close"
          :aria-label="$t('playPage.gameDisconnect')"
          class="disconnect"
          :color="touchDevice ? undefined : 'negative'"
          tabindex="-1"
          @click="onDisconnect"
        >
          <span v-if="!touchDevice" class="gt-md q-ml-xs">{{ $t('playPage.gameDisconnect') }}</span>
          <q-tooltip class="lt-lg">{{ $t('playPage.gameDisconnect') }}</q-tooltip>
        </q-btn>
      </div>
      <!-- Debug overlay -->
      <div
        v-if="editing ? page === 'debug' : showDebug"
        data-move="debug"
        :style="gamePosition(positions.debug)"
        class="debug-overlay"
      >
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

import { useGameLayout, gamePosition } from 'src/composables/useGameLayout'
import GameVideo from './GameVideo.vue'
const gameVideo = ref(null)
const android = isAndroidApp()
const immersive = ref(false)
const touchDevice = hasTouchGameControls()
const controls = ref(readPreferences())
const keyboard = ref(false)
const settingsOpen = ref(false)
const {
  editing,
  positions,
  page,
  selected,
  size,
  editLayout,
  finishLayout,
  resetLayout,
  intercept,
} = useGameLayout(controls)
const lowerTools = ref(false)
const layoutTabs = [
  { key: 'pad', icon: 'mdi-gamepad-variant', label: 'gameTouch' },
  { key: 'mouse', icon: 'mdi-mouse', label: 'gameTrackpad' },
  { key: 'keyboard', icon: 'mdi-keyboard', label: 'gameKeyboard' },
  { key: 'debug', icon: 'mdi-bug-outline', label: 'gameDebug' },
]
function updateFrame(frame) {
  if (!editing.value) controls.value.touchLayout = { ...controls.value.touchLayout, pip: frame }
}
function toggleGameVideo() {
  gameVideo.value?.toggle()
  toolbarVisible.value = false
}
function beginEdit() {
  settingsOpen.value = keyboard.value = lowerTools.value = false
  if (gameVideo.value?.visible) gameVideo.value.close()
  editLayout()
}
const fields = [
  { key: 'lockRadius', min: 110, max: 220, step: 5 },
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
      ...Object.fromEntries(
        ['touchMode', 'touchLayout', 'lockLeft', 'lockRight', ...fields.map((f) => f.key)].map(
          (k) => [k, value[k]],
        ),
      ),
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
  if (editing.value && !stopRequested) {
    finishLayout(false)
    return false
  }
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
  --game-glass: #0c182bc4;
  --game-panel: #0c182bea;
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
  background: var(--game-panel);
  color: #ddf5ff;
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
  background: var(--game-glass);
  border: 1px solid #ffffff50;
  width: 40px;
  height: 40px;
}
.tool-divider {
  flex: 0 0 1px;
  height: 22px;
  margin-inline: 5px;
  background: #ffffff45;
}
.quality {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-inline: 5px;
  font-variant-numeric: tabular-nums;
  color: #8ce5b5;
  font-size: 12px;
}
.slow {
  color: #ffb56a;
}
.pad-options {
  position: absolute;
  z-index: 11;
  top: calc(max(6px, env(safe-area-inset-top)) + 56px);
  left: 50%;
  transform: translateX(-50%);
  background: var(--game-panel);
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
  top: max(6px, env(safe-area-inset-top));
  max-width: calc(100% - 104px);
  overflow-x: auto;
  scrollbar-width: none;
  .q-btn {
    flex: 0 0 42px;
    height: 42px;
    border-radius: 50%;
  }
  [aria-pressed='true'] {
    background: var(--game-active);
  }
  .disconnect {
    color: #ffaba8;
  }
}
.stream-toolbar {
  position: absolute;
  top: 0;
  left: 50%;
  transform: translateX(-50%);
  &:not(.mobile) {
    background: var(--game-panel);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-top: none;
    border-radius: 0 0 8px 8px;
    padding: 4px 16px;
    gap: 8px;
  }
  display: flex;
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
.layout-tools {
  position: absolute;
  z-index: 40;
  top: 28%;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  padding: 4px;
  max-width: 98%;
  background: var(--game-panel);
  border: 1px solid #82ceff88;
  border-radius: 16px;
  color: white;
  .q-btn {
    min-width: min(11vw, 42px);
    min-height: 40px;
  }
  [aria-pressed='true'] {
    background: #1468bf;
    border-radius: 10px;
  }
  .layout-size,
  .layout-hint {
    position: absolute;
    top: calc(100% + 4px);
    left: 0;
    right: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    background: var(--game-panel);
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 13px;
    min-height: 36px;
    text-align: center;
    input {
      flex: 1;
      min-width: 0;
      accent-color: #70dcff;
      height: 32px;
    }
    output {
      min-width: 42px;
      font-variant-numeric: tabular-nums;
    }
  }
  &.low {
    .layout-size,
    .layout-hint {
      top: auto;
      bottom: calc(100% + 4px);
    }
    top: auto;
    bottom: 20%;
  }
}
.editing {
  touch-action: none;
  user-select: none;
  &::before {
    content: '';
    position: absolute;
    inset: 0;
    z-index: 1;
    background: #040d1d77;
  }
  :deep([data-move]) {
    outline: 1px dashed #7ccaff;
    cursor: move;
    touch-action: none;
    pointer-events: auto;
  }
  :deep([data-selected]) {
    outline: 2px solid #70dcff;
    outline-offset: 2px;
    border-radius: 12px;
  }
  :deep([data-move] *) {
    pointer-events: none;
  }
}
</style>
