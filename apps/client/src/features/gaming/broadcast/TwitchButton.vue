<template>
  <q-btn
    v-if="enabled"
    flat
    dense
    :size="touch ? '15px' : 'sm'"
    :color="active ? 'red-4' : 'deep-purple-3'"
    icon="mdi-broadcast"
    :aria-expanded="expanded"
    :aria-label="controlsTitle + ' · ' + stateLabel"
    @click.stop="toggleBar"
  >
    <q-badge v-if="active" floating rounded :color="status === 'live' ? 'red-5' : 'amber-6'" />
    <q-tooltip>{{ controlsTitle }} · {{ stateLabel }}</q-tooltip>
  </q-btn>
  <Teleport v-if="enabled && expanded && dock" :to="dock">
    <div class="twitch-controls" role="group" :aria-label="controlsTitle" @click.stop>
      <template v-if="!choosing">
        <span class="state" role="status"
          ><q-icon :name="paused ? 'mdi-pause-circle' : 'mdi-broadcast'" size="18px" />
          {{ stateLabel }}
          <span
            v-if="duration"
            class="broadcast-time"
            :aria-label="relay ? duration : t('twitch.elapsed', { time: duration })"
            >{{ duration }}</span
          >
        </span>
        <q-btn
          dense
          unelevated
          no-caps
          :color="active ? 'red-9' : 'deep-purple-7'"
          :icon="active ? 'mdi-stop' : 'mdi-broadcast'"
          :loading="busy"
          :disable="changingPause"
          :aria-label="label"
          :label="t(active ? 'twitch.end' : relay ? 'twitch.relayStart' : 'twitch.broadcast')"
          @click.stop="toggle"
        />
        <template v-if="studioMeta && !paused">
          <div class="studio-levels" :title="t('twitch.levels')">
            <label v-for="(icon, source) in meterIcons" :key="source">
              <q-icon :name="icon" />
              <meter min="0" max="1" :value="meters[source] || 0" :aria-label="t('twitch.level_' + source)" />
            </label>
          </div>
          <q-btn dense round flat icon="mdi-pencil" :aria-label="t('twitch.editBroadcast')" @click.stop="editBroadcast" />
        </template>
        <q-btn
          v-if="relay && status === 'live'"
          dense
          round
          flat
          :icon="paused ? 'mdi-play' : 'mdi-pause'"
          :color="paused ? 'amber-4' : 'white'"
          :aria-label="pauseLabel"
          :aria-pressed="paused"
          :loading="changingPause"
          :disable="busy"
          @click.stop="changePause"
        >
          <q-tooltip>{{ pauseLabel }}</q-tooltip>
        </q-btn>
        <template v-if="relay && status === 'live' && !paused">
          <q-btn
            v-for="kind in ['facecam', 'mic']"
            :key="kind"
            flat
            dense
            round
            :icon="
              states[kind] === 'pending'
                ? 'mdi-loading'
                : (kind === 'mic' ? 'mdi-microphone' : 'mdi-video') +
                  (states[kind] === 'off' ? '-off' : '')
            "
            :aria-label="t('twitch.' + kind)"
            :aria-pressed="states[kind] !== 'off'"
            :color="states[kind] === 'live' ? 'red-4' : 'white'"
            @click.stop="toggleDevice(kind)"
          >
            <q-tooltip>{{ t('twitch.' + kind) }}</q-tooltip></q-btn
          ></template
        >
        <q-btn
          v-if="relay && status === 'live' && !paused"
          flat
          dense
          round
          icon="mdi-content-cut"
          :loading="clipping"
          :aria-label="t('twitch.clip')"
          @click.stop="clip"
          ><q-tooltip>{{ t('twitch.clip') }}</q-tooltip></q-btn
        >
        <q-btn
          flat
          dense
          no-caps
          icon="mdi-chat-outline"
          :label="t('twitch.chat')"
          :aria-label="t('twitch.showChat')"
          :aria-pressed="chat"
          :color="chat ? 'deep-purple-2' : 'white'"
          @click.stop="toggleChat"
        >
          <q-tooltip>{{ t('twitch.privateChat') }}</q-tooltip>
        </q-btn>
        <q-btn
          v-if="channel && !relay && !linked && !pinned"
          dense
          flat
          round
          icon="mdi-pencil-outline"
          :aria-label="t('twitch.editChannel')"
          @click.stop="choose"
        />
      </template>
      <form v-else @submit.prevent="showChannel" @keydown.stop @keyup.stop>
        <input
          v-model="draft"
          autofocus
          autocomplete="off"
          autocapitalize="off"
          spellcheck="false"
          maxlength="26"
          :placeholder="t('twitch.channel')"
          :aria-label="t('twitch.channel')"
          @keydown.esc.prevent="choosing = false"
        />
        <q-btn
          dense
          flat
          type="submit"
          icon="mdi-check"
          :aria-label="t('twitch.showChat')"
          :disable="!normalizeChannel(draft)"
        />
        <q-btn
          dense
          flat
          icon="mdi-close"
          :aria-label="t('playPage.cancel')"
          @click="choosing = false"
        />
      </form>
    </div>
  </Teleport>
  <Teleport v-if="screen && preview" :to="screen">
    <div
      ref="previewHost"
      class="facecam-preview"
      :class="{ locked }"
      :style="previewStyle"
      @pointerdown.stop.prevent="beginPreview"
      @pointermove.stop="movePreview"
      @pointerup.stop="finishPreview"
      @pointercancel.stop="finishPreview"
      @lostpointercapture="finishPreview"
      @wheel.stop.prevent="wheelPreview"
      @dblclick.stop="resetPreview"
      role="img"
      :aria-label="t('twitch.preview')"
    />
  </Teleport>
  <Teleport
    v-if="screen && !expanded && (states.facecam === 'live' || states.mic === 'live')"
    :to="screen"
    ><div class="device-indicator" role="status" :aria-label="t('twitch.deviceLive')">
      <q-icon v-if="states.facecam === 'live'" name="mdi-video" /><q-icon
        v-if="states.mic === 'live'"
        name="mdi-microphone"
      /></div
  ></Teleport>
  <Teleport v-if="chat && screen && channel" :to="screen">
    <TwitchChat @snapshot="studioSnapshot" ref="chatView" :relay="relay" :key="channel" :channel="channel" :user-id="userId" />
  </Teleport>
  <q-dialog v-model="editingBroadcast">
    <q-card class="bg-dark text-white" style="width: 420px; max-width: 90vw" @keydown.stop>
      <q-card-section class="text-h6">{{ t('twitch.editBroadcast') }}</q-card-section>
      <q-card-section class="q-gutter-sm">
        <q-input dark outlined dense v-model="editor.title" maxlength="100" :label="t('twitch.streamTitle')" />
        <q-input dark outlined dense v-model="editor.category" maxlength="100" :label="t('twitch.streamCategory')" />
        <q-input dark outlined dense v-model="editor.tags" :label="t('twitch.streamTags')" />
      </q-card-section>
      <q-card-actions align="right">
        <q-btn flat :label="t('common.cancel')" @click="editingBroadcast = false" />
        <q-btn color="primary" :disable="!validMetadata" :loading="savingMetadata" :label="t('common.save')" @click="saveBroadcast" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { gameDrag, gamePosition } from 'src/features/gaming/controllers/useGameLayout'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import { useBroadcastDevices } from 'src/features/gaming/broadcast/useBroadcastDevices'
import TwitchChat from './TwitchChat.vue'
import { normalizeChannel } from 'src/features/gaming/broadcast/twitchChat'
import { twitchOptions, readPreferences, writePreferences } from 'src/features/gaming/sessions/gamePreferences'
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { useInterval } from 'src/shared/composables/useInterval'
import { twitchAccount, twitchChannel, twitchCommand } from 'src/features/gaming/sessions/coordinatorService'
const emit = defineEmits(['frame'])
const props = defineProps({
  frame: Object,
  locked: Boolean,
  sessionId: { type: String, required: true },
  touch: Boolean,
  toolbarVisible: { type: Boolean, default: true },
  screen: Object,
  dock: Object,
  userId: String,
})
const open = defineModel('open', { type: Boolean, default: false })
const chat = ref(false)
const choosing = ref(false)
const draft = ref('')
const channel = ref(normalizeChannel(readPreferences().twitchChannels?.[props.userId] || ''))

function choose() {
  draft.value = channel.value
  choosing.value = true
}
function toggleChat() {
  if (!channel.value) return choose()
  chat.value = !chat.value
}
function showChannel() {
  const name = normalizeChannel(draft.value)
  if (!name) return
  channel.value = name
  chat.value = true
  choosing.value = false
  if (props.userId) {
    const prefs = readPreferences()
    writePreferences({
      ...prefs,
      twitchChannels: { ...prefs.twitchChannels, [props.userId]: name },
    })
  }
}
const { t } = useI18n()
const q = useQuasar()
const enabled = ref(false)
const status = ref('unknown')
// Keep the dock pinned across transient status errors, including on a handoff.
const pinned = ref(false)
const expanded = computed(() => props.toolbarVisible && (open.value || pinned.value))
let autoJoined = false
watch(status, (value) => {
  if (value === 'unknown') return
  if (value === 'live' && !autoJoined && channel.value && twitchOptions(props.userId).autoChat) {
    autoJoined = !chat.value
    chat.value = true
  } else if (['off', 'failed'].includes(value) && autoJoined) {
    chat.value = false
    autoJoined = false
  }
  pinned.value = value === 'starting' || value === 'live'
  if (pinned.value) open.value = false
})
watch(expanded, (visible) => {
  if (!visible) choosing.value = false
})
function toggleBar() {
  if (pinned.value) {
    choosing.value = false
    void getInfo()
  } else open.value = !open.value
}
const relay = ref(false)
const paused = ref(false)
const changingPause = ref(false)
const pauseLabel = computed(() => t(paused.value ? 'twitch.resumeStudio' : 'twitch.pauseStudio'))
async function changePause() {
  if (!relay.value || status.value !== 'live' || changingPause.value || busy.value) return
  const pause = !paused.value
  revision++
  changingPause.value = true
  if (pause) stopAll()
  try {
    const result = await twitchCommand(props.sessionId, pause ? 'pause' : 'resume')
    if (result !== (pause ? 'paused' : 'live')) throw Error()
    paused.value = pause
  } catch {
    q.notify({ type: 'negative', message: t('twitch.pauseUnknown') })
  } finally {
    revision++
    changingPause.value = false
    void getInfo()
  }
}
watch(paused, (value) => {
  if (value) stopAll()
})
const cutout = computed(() => twitchOptions(props.userId).facecamCutout !== false)
const { states, preview, stopAll, toggleDevice } = useBroadcastDevices(
  () => props.sessionId,
  () => relay.value && status.value === 'live' && !paused.value && !changingPause.value,
  (kind, reason) =>
    q.notify({ type: 'negative', message: t('twitch.' + reason, { name: t('twitch.' + kind) }) }),
  () => cutout.value,
)
const previewHost = ref(null)
const moving = ref(null)
const point = computed(() => moving.value ?? props.frame)
const previewStyle = computed(() => ({
  ...gamePosition(point.value && { x: point.value.x, y: point.value.y }),
  '--camera-size': (point.value?.size ?? 100) / 100,
}))
const fingers = new Map()
let drag, pinch
function distance() {
  const [a, b] = fingers.values()
  return Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY))
}
function sized(value) {
  return Math.max(50, Math.min(200, Math.round(value)))
}
function beginPreview(e) {
  if (props.locked || e.button !== 0 || fingers.size >= 2) return
  const host = e.currentTarget
  host.setPointerCapture(e.pointerId)
  fingers.set(e.pointerId, e)
  drag = gameDrag(host, e)
  if (fingers.size === 2)
    pinch = { distance: distance(), size: point.value?.size ?? 100, origin: drag(e) }
}
function movePreview(e) {
  if (!fingers.has(e.pointerId) || props.locked) return
  fingers.set(e.pointerId, e)
  moving.value =
    fingers.size === 2
      ? { ...pinch.origin, size: sized((pinch.size * distance()) / pinch.distance) }
      : { ...drag(e), size: point.value?.size ?? 100 }
}
function finishPreview(e) {
  if (!fingers.delete(e.pointerId)) return
  if (fingers.size) {
    drag = gameDrag(e.currentTarget, fingers.values().next().value)
    return
  }
  if (moving.value && !props.locked) emit('frame', moving.value)
  moving.value = null
}
function wheelPreview(e) {
  if (props.locked || fingers.size) return
  emit('frame', {
    ...gameDrag(e.currentTarget, e)(e),
    size: sized((point.value?.size ?? 100) - Math.sign(e.deltaY) * 10),
  })
}
function resetPreview() {
  if (!props.locked) emit('frame', undefined)
}
watch([preview, () => props.locked], () => {
  fingers.clear()
  moving.value = null
})

watch(
  [previewHost, preview, expanded, () => props.dock],
  ([host, canvas, showBar, dock], _, cleanup) => {
    if (!host || !canvas) return
    host.replaceChildren(canvas)
    const screen = host.parentElement
    const toolbar = dock?.parentElement
    function place() {
      host.style.translate = ''
      host.classList.remove('opposite')
      if (point.value) return
      const box = host.getBoundingClientRect()
      const bar = showBar && toolbar?.getBoundingClientRect()
      const shift =
        bar && box.left < bar.right && box.right > bar.left
          ? Math.max(0, bar.bottom + 8 - box.top)
          : 0
      const pip = screen.querySelector('.pip-target')?.getBoundingClientRect()
      if (
        pip?.width &&
        pip.left < box.right &&
        pip.right > box.left &&
        pip.top < box.bottom + shift &&
        pip.bottom > box.top + shift
      )
        host.classList.add('opposite')
      const finalBox = host.getBoundingClientRect()
      if (bar && finalBox.left < bar.right && finalBox.right > bar.left)
        host.style.translate =
          '0 ' +
          Math.max(
            0,
            Math.min(
              screen.getBoundingClientRect().bottom - finalBox.bottom,
              bar.bottom + 8 - finalBox.top,
            ),
          ) +
          'px'
    }
    const stopPlace = watch(point, place, { flush: 'post' })
    const resize = new ResizeObserver(place)
    resize.observe(screen)
    if (toolbar) resize.observe(toolbar)
    const movement = new MutationObserver(place)
    function trackPip() {
      movement.disconnect()
      const pip = screen.querySelector('.pip-target')
      if (pip) movement.observe(pip, { attributes: true, attributeFilter: ['style', 'class'] })
      place()
    }
    const children = new MutationObserver(trackPip)
    children.observe(screen, { childList: true })
    trackPip()
    cleanup(() => {
      stopPlace()
      resize.disconnect()
      movement.disconnect()
      children.disconnect()
    })
  },
  { flush: 'post' },
)
const clipping = ref(false)
async function clip() {
  if (clipping.value) return
  clipping.value = true
  try {
    await twitchCommand(props.sessionId, 'clip')
    q.notify({ message: t('twitch.clipQueued') })
  } catch {
    q.notify({ type: 'negative', message: t('twitch.clipFailed') })
  } finally {
    clipping.value = false
  }
}
const controlsTitle = computed(() => (relay.value ? 'ContentCreatorr' : t('twitch.controls')))
const linked = ref(false)
const viewers = ref(null)
const partial = ref(false)
const viewerLabel = computed(() => {
  if (viewers.value == null) return t('twitch.viewersUnknown')
  const key = partial.value ? 'twitch.viewersMinimum' : 'twitch.viewers'
  return t(key, { count: viewers.value })
})
function startBroadcast() {
  if (status.value === 'off') return toggle()
}
const chatView = ref(null)
const messages = computed(() => chat.value ? chatView.value?.messages ?? [] : [])
const startedAt = ref(null)
const duration = ref('')
const clock = useInterval(
  () => {
    const seconds = Math.max(0, Math.floor((Date.now() - startedAt.value) / 1000))
    duration.value =
      seconds < 3600 ? '0:' + formatTime(seconds).padStart(5, '0') : formatTime(seconds)
  },
  1000,
  { runImmediately: true },
)
watch([expanded, startedAt], ([visible, start]) => {
  clock.stop()
  duration.value = ''
  if (visible && start != null) clock.start()
})
const studioMeta = ref(null)
const meters = ref({})
const meterIcons = { streamarr: 'mdi-controller', streamarr_mic: 'mdi-microphone', master: 'mdi-volume-high' }
const editingBroadcast = ref(false)
const savingMetadata = ref(false)
const editor = ref({ title: '', category: '', tags: '' })
const enteredTags = computed(() => [...new Set(editor.value.tags.split(',').map(tag => tag.trim()).filter(Boolean))])
const validMetadata = computed(() => editor.value.title.trim() && editor.value.category.trim() &&
  enteredTags.value.length <= 24 && enteredTags.value.every(tag => tag.length <= 40))
function editBroadcast() {
  const { title, category, tags } = studioMeta.value
  editor.value = { title, category, tags: tags.join(', ') }
  editingBroadcast.value = true
}
async function saveBroadcast() {
  if (!validMetadata.value || !studioMeta.value || savingMetadata.value || paused.value) return
  const payload = { title: editor.value.title.trim(), category: editor.value.category.trim(), tags: enteredTags.value }
  savingMetadata.value = true
  try {
    await twitchCommand(props.sessionId, 'metadata', payload)
    editingBroadcast.value = false
    if (studioMeta.value) studioMeta.value = payload
  } catch {
    failed()
  } finally {
    savingMetadata.value = false
  }
}
function studioSnapshot(snapshot) {
  if (!relay.value || status.value !== 'live' || changingPause.value) return
  if (typeof snapshot.paused === 'boolean') paused.value = snapshot.paused
  meters.value = snapshot.meters || {}
  studioMeta.value = snapshot.game_metadata || null
  if (!studioMeta.value || paused.value) editingBroadcast.value = false
}
let fetching = false
async function getInfo() {
  if (
    changingPause.value ||
    (!linked.value && !relay.value) ||
    !expanded.value ||
    status.value !== 'live' ||
    fetching
  )
    return
  fetching = true
  try {
    const version = revision
    const channelStatus = await twitchChannel()
    if (version !== revision || status.value !== 'live') return
    studioSnapshot(channelStatus)
    const start = Date.parse(channelStatus.started_at)
    if (Number.isFinite(start)) startedAt.value = start
    partial.value = channelStatus.viewers_partial === true
    viewers.value = status.value === 'live' ? (channelStatus.viewers ?? null) : null
  } catch {
    viewers.value = null
  } finally {
    fetching = false
  }
}
// The relay chat already polls the same snapshot every two seconds.
useInterval(() => {
  if (relay.value && !chatView.value) void getInfo()
}, 2000, { immediate: true })
useInterval(() => {
  if (!relay.value) void getInfo()
}, 20000, { immediate: true })
watch([expanded, status, linked, relay], () => {
  if (status.value !== 'live') {
    studioMeta.value = null
    editingBroadcast.value = false
    paused.value = false
    viewers.value = null
    startedAt.value = null
  }
  void getInfo()
})
const stateLabel = computed(() =>
  status.value === 'live' && relay.value
    ? paused.value
      ? t('twitch.paused')
      : t('twitch.toStudio')
    : status.value === 'live' && viewers.value != null
      ? 'LIVE'
      : t('twitch.' + (status.value === 'starting' ? 'connecting' : status.value)),
)
defineExpose({ relay, viewers, partial, viewerLabel, status, startBroadcast, paused, duration, stateLabel, messages, states })
const busy = ref(false)
const active = computed(() => ['starting', 'live', 'unknown'].includes(status.value))
const label = computed(() =>
  relay.value
    ? t(active.value ? 'twitch.relayStop' : 'twitch.relayStart')
    : t(active.value ? 'twitch.stop' : 'twitch.start'),
)
let revision = 0
let checking = false
function failed() {
  q.notify({ type: 'negative', message: t(relay.value ? 'twitch.relayError' : 'twitch.error') })
}
async function refresh() {
  if (!enabled.value || busy.value || changingPause.value || checking) return
  checking = true
  const version = revision
  try {
    const result = await twitchCommand(props.sessionId, 'status')
    if (version !== revision) return
    const current = result.status ?? result
    if (current === 'live' && startedAt.value == null && Number.isFinite(result.elapsed_seconds)) {
      startedAt.value = Date.now() - result.elapsed_seconds * 1000
    }
    if (current === 'failed' && status.value !== 'failed') failed()
    status.value = current
  } catch {
    if (version === revision) status.value = 'unknown'
  } finally {
    checking = false
  }
}
useInterval(refresh, 4000, { immediate: true })
onMounted(async () => {
  const account = await twitchAccount().catch(() => null)
  if (!account?.configured) return
  relay.value = !!account.relay
  enabled.value = true
  linked.value = !!account.linked
  if (account.login) channel.value = account.login
  await refresh()
})
async function toggle() {
  if (busy.value) return
  const action = active.value ? 'stop' : 'start'
  if (action === 'stop') stopAll()
  revision++
  busy.value = true
  try {
    status.value = await twitchCommand(props.sessionId, action)
    if (status.value === 'failed') failed()
    if (status.value === 'starting')
      q.notify({
        message: relay.value ? 'ContentCreatorr' : t('twitch.starting'),
        icon: 'mdi-broadcast',
      })
  } catch {
    status.value = 'unknown'
    failed()
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.facecam-preview {
  position: absolute;
  top: max(12px, env(safe-area-inset-top));
  right: max(14px, env(safe-area-inset-right));
  width: calc(min(20%, 32vh, 240px) * var(--camera-size, 1));
  aspect-ratio: 16/9;
  border-radius: 9px;
  overflow: hidden;
  box-shadow:
    0 0 0 1px #ffffff42,
    0 3px 12px #0007;
  touch-action: none;
  cursor: move;
  pointer-events: auto;
  z-index: 2;
}
.facecam-preview.locked {
  pointer-events: none;
}
.facecam-preview.opposite {
  right: auto;
  left: max(14px, env(safe-area-inset-left));
}
.facecam-preview :deep(canvas) {
  pointer-events: none;
  display: block;
  width: 100%;
  height: 100%;
}

.device-indicator {
  position: absolute;
  top: 6px;
  right: max(12px, env(safe-area-inset-right));
  color: white;
  background: #b81f36;
  border-radius: 12px;
  padding: 3px 7px;
  pointer-events: none;
  z-index: 11;
  display: flex;
  gap: 4px;
}
.studio-levels label { display: flex; align-items: center; gap: 4px; font-size: 11px; }
.studio-levels meter { width: 42px; height: 8px; }
.twitch-controls {
  max-width: 95vw;
  overflow-x: auto;
  scrollbar-width: none;
  flex-shrink: 0;
}

.twitch-controls,
form {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
.broadcast-time {
  font-variant-numeric: tabular-nums;
}
.state {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 0 6px;
  color: #e4d7ff;
  font-weight: 600;
}
.twitch-controls .q-btn {
  min-height: 36px;
  border-radius: 16px;
  padding: 0 9px;
  font-size: 13px;
}
.twitch-controls [aria-pressed='true'] {
  background: #805ad544;
}
input {
  background: #0005;
  color: white;
  border: 1px solid #ffffff50;
  padding: 6px 10px;
  border-radius: 14px;
  width: min(190px, 42cqw);
}
input::placeholder {
  color: #eee;
}
</style>
