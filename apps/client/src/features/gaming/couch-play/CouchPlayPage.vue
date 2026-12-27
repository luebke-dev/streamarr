<template>
  <main
    class="couch-wall"
    :class="{ 'native-wall': native && !fault }"
    @pointermove="show"
    @pointerdown="show"
  >
    <div v-if="fault" class="absolute-center text-center">
      <p role="alert">{{ label(fault) }}</p>
      <q-btn color="primary" no-caps :label="label('back')" to="/" replace />
    </div>
    <template v-else>
      <section
        v-for="(s, i) in screens"
        :key="i"
        v-show="!monitors[i]"
        class="seat"
        :style="bounds(rects[i])"
        :aria-label="player(i)"
      >
        <video
          v-if="!native"
          autoplay
          playsinline
          @playing="s.needsPlay = false"
          disablepictureinpicture
          :ref="(el) => (s.video = el)"
        />
        <div v-if="s.phase !== 'playing'" class="seat-status">
          <div class="q-mb-sm text-grey-5">{{ player(i) }}</div>
          <strong>{{ s.seat.title }}</strong>
          <template v-if="s.phase === 'pair'">
            <div class="code">{{ s.code }}</div>
            <small>{{ label('pair') }}</small>
            <small class="q-mt-sm text-grey-5">{{ label('codeHint') }}</small>
          </template>
          <template v-else-if="inProgress(s.phase)">
            <q-spinner class="q-my-sm" size="24px" color="primary" />
            <span>{{ label('launching') }}</span>
          </template>
          <template v-else>
            <p class="text-grey-4 q-mt-sm" role="alert">{{ label(s.phase) }}</p>
            <q-btn
              dense
              flat
              no-caps
              icon="mdi-refresh"
              :label="label('retry')"
              @click="s.start()"
            />
          </template>
        </div>
        <q-btn
          v-if="s.needsPlay"
          class="absolute-center"
          round
          icon="mdi-play"
          color="primary"
          :aria-label="label('playVideo')"
          @click="play(s)"
        />
      </section>
      <div
        v-for="(s, i) in screens"
        :key="'pad-' + i"
        class="seat controls"
        :style="bounds(controlRects[i])"
      >
        <div
          v-if="
            (s.phase === 'playing' || monitors[i]) &&
            (visible || assigning === i || s.phase === 'failed')
          "
          class="seat-actions"
        >
          <div class="row no-wrap items-center">
            <span class="player-number">{{ i + 1 }}</span>
            <span class="ellipsis q-mx-sm col">{{ s.seat.title }}</span>
            <q-btn
              v-if="i > 0 && (outputs.length || monitors[i])"
              round
              flat
              dense
              :icon="monitors[i] ? 'mdi-monitor-multiple' : 'mdi-monitor-share'"
              :loading="moving"
              :color="monitors[i] ? 'primary' : undefined"
              :aria-label="label('monitor', { n: i + 1 })"
            >
              <q-menu dark @before-show="hold = true" @hide="resumeControls">
                <q-list dark>
                  <q-item-label header>{{ label('monitor', { n: i + 1 }) }}</q-item-label>
                  <q-item
                    v-close-popup
                    clickable
                    :active="!monitors[i]"
                    @click="moveScreen(i, null)"
                  >
                    <q-item-section avatar><q-icon name="mdi-view-grid-outline" /></q-item-section>
                    <q-item-section>{{ label('local') }}</q-item-section>
                  </q-item>
                  <q-item
                    v-for="output in outputs"
                    :key="output.id"
                    v-close-popup
                    clickable
                    :active="monitors[i] === output.id"
                    @click="moveScreen(i, output.id)"
                  >
                    <q-item-section avatar><q-icon name="mdi-monitor" /></q-item-section>
                    <q-item-section>{{ output.label }}</q-item-section>
                  </q-item>
                </q-list>
              </q-menu>
            </q-btn>
            <q-btn
              dense
              round
              flat
              :icon="s.volume ? 'mdi-volume-high' : 'mdi-volume-off'"
              :aria-label="label('listen', { n: i + 1 })"
              @click="s.volume = s.volume ? 0 : 85"
            />
          </div>
          <q-btn
            v-if="s.phase === 'failed'"
            dense
            flat
            no-caps
            icon="mdi-refresh"
            :label="label('retry')"
            @click="s.start()"
          />
          <q-linear-progress v-else-if="inProgress(s.phase)" indeterminate />
          <q-slider
            v-else
            v-model="s.volume"
            dense
            color="primary"
            :min="0"
            :max="100"
            :aria-label="label('volume', { n: i + 1 })"
          />
          <q-btn
            flat
            dense
            no-caps
            align="left"
            class="full-width"
            icon="mdi-controller"
            :color="assigning === i ? 'primary' : 'white'"
            :aria-label="label('assign') + ' ' + (i + 1)"
            :label="assigning === i ? label('press') : padLabel(i)"
            @click="select(i)"
          />
        </div>
      </div>
      <header v-if="visible">
        <q-btn
          v-if="controllerHost"
          round
          flat
          dense
          icon="mdi-cellphone-wireless"
          :aria-label="label('addPhone')"
          @click="offerPhone"
        >
          <q-tooltip>{{ label('addPhone') }}</q-tooltip>
        </q-btn>
        <q-btn
          v-if="screens.length > 1"
          flat
          dense
          round
          icon="mdi-view-grid-outline"
          :aria-label="label('layout')"
        >
          <q-menu dark @before-show="hold = true" @hide="resumeControls">
            <q-list dark>
              <template v-if="screens.length === 4 && outputs.length">
                <q-item
                  v-for="output in outputs"
                  :key="output.id"
                  v-close-popup
                  clickable
                  :active="twoAndTwo(output.id).every((id, i) => monitors[i] === id)"
                  :disable="moving"
                  @click="arrange(twoAndTwo(output.id))"
                >
                  <q-item-section avatar><q-icon name="mdi-monitor-multiple" /></q-item-section>
                  <q-item-section>
                    <q-item-label>{{ label('dual') }}</q-item-label>
                    <q-item-label caption>{{
                      label('dualTarget', { target: output.label })
                    }}</q-item-label>
                  </q-item-section>
                </q-item>
              </template>
              <q-item
                v-if="monitors.some(Boolean)"
                v-close-popup
                clickable
                :disable="moving"
                @click="arrange(monitors.map(() => null))"
              >
                <q-item-section avatar><q-icon name="mdi-monitor" /></q-item-section>
                <q-item-section>{{ label('allLocal') }}</q-item-section>
              </q-item>
              <q-separator
                v-if="monitors.some(Boolean) || (screens.length === 4 && outputs.length)"
              />
              <q-item
                v-for="id in layouts"
                :key="id"
                v-close-popup
                clickable
                :active="layout === id"
                @click="layout = id"
              >
                <q-item-section>{{ label(id) }}</q-item-section>
              </q-item>
            </q-list>
          </q-menu>
        </q-btn>
        <q-btn
          flat
          dense
          round
          icon="mdi-eye-off-outline"
          :aria-label="label('controlsOff')"
          @click="visible = false"
        />
        <q-btn
          color="negative"
          dense
          round
          unelevated
          icon="mdi-stop"
          :aria-label="label('end')"
          @click="exit"
        />
      </header>
      <q-dialog :model-value="!!phone" @update:model-value="phone = null" @hide="resumeControls">
        <CouchControllerInvite
          v-if="phone"
          :target="phone"
          :screens="phoneTargets"
          @close="phone = null"
        />
      </q-dialog>
    </template>
  </main>
</template>

<script setup>
import { computed, ref, reactive, onMounted, onBeforeUnmount } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Dialog, Notify, useQuasar } from 'quasar'
import { desktopGame } from 'src/platform/desktop/game'
import { usePartyStore } from 'src/features/parties/party'
import { useCouchScreen } from 'src/features/gaming/couch-play/useCouchScreen'
import CouchControllerInvite from 'src/features/gaming/couch-play/CouchControllerInvite.vue'
import { useCouchControls } from 'src/features/gaming/couch-play/useCouchControls'
import { usesNativeGameStream } from 'src/features/gaming/streaming/useNativeGameStream'
import { screenLayout, screenTiles } from 'src/features/gaming/couch-play/couchLayout'

const { t } = useI18n()
const label = (key, values = {}) =>
  t(key === 'preparingRunner' ? 'playPage.preparingRunner' : 'party.couch.' + key, values)
const player = (i) => label('player', { n: i + 1 })
const route = useRoute()
const router = useRouter()
const $q = useQuasar()
const plan = usePartyStore().takeScreens(route.query.lobby)
const fault = ref(plan ? '' : 'expiredPlan')
const wall = crypto.randomUUID()
const native =
  usesNativeGameStream() && $q.platform.is.linux
    ? (request) => desktopGame.couch(wall, request)
    : null
const screens = (plan?.screens || []).map((s, i) => reactive(useCouchScreen(s, i, native)))
const layout = ref(plan?.layout || 'auto')
const layouts = ['auto', 'horizontal', 'vertical', ...(screens.length > 2 ? ['grid'] : [])]
const monitors = ref(screens.map(() => null))
const tilesFor = (targets, available) =>
  screenTiles(targets, layout.value, $q.screen.width, $q.screen.height, available)
const controlRects = computed(() =>
  monitors.value.some(Boolean)
    ? screenLayout(screens.length, 'horizontal', $q.screen.width, $q.screen.height)
    : rects.value,
)
const {
  rects,
  connected,
  assigning,
  routing,
  select,
  start,
  stop,
  blocked,
  outputs,
  move,
  moving,
} = useCouchControls(
  screens,
  tilesFor,
  native,
  () => {
    if (visible.value) visible.value = false
    else show()
  },
  monitors,
)
const twoAndTwo = (output) => [null, null, output, output]
function moveScreen(player, output) {
  return arrange(monitors.value.map((id, i) => (i === player ? output : id)))
}
async function arrange(targets) {
  try {
    await move(targets)
  } catch {
    Notify.create({ type: 'warning', message: label('moveFailed') })
  }
}
const visible = ref(true)
const hold = ref(false)
const phone = ref(null)
const phoneTargets = computed(() => screens.map((screen) => screen.controllerTarget()))
const controllerHost = computed(() => phoneTargets.value.find((target) => target?.session_id))
function offerPhone() {
  if (!controllerHost.value) return
  hold.value = true
  phone.value = controllerHost.value
}
let timer,
  leaving = false,
  finished
function padLabel(i) {
  const index = routing.value.indexOf(i)
  return connected.value[index] ? label('assigned', { n: index + 1 }) : label('padMissing')
}
function bounds([x, y, w, h]) {
  return { left: x * 100 + '%', top: y * 100 + '%', width: w * 100 + '%', height: h * 100 + '%' }
}
function inProgress(phase) {
  return ['connecting', 'queued', 'launching', 'preparingRunner'].includes(phase)
}
function resumeControls() {
  hold.value = false
  show()
}
function show() {
  visible.value = true
  clearTimeout(timer)
  timer = setTimeout(() => {
    if (!hold.value && assigning.value === null) visible.value = false
  }, 5500)
}
async function play(screen) {
  if (!screen.video?.srcObject) return
  try {
    await screen.video.play()
    screen.needsPlay = false
  } catch {
    screen.needsPlay = true
  }
}
function key(event) {
  if (event.key !== 'Escape' || blocked.value || hold.value) return
  event.preventDefault()
  if (assigning.value !== null) select(assigning.value)
  else if (!visible.value) show()
  else exit()
}
function exit() {
  if (!leaving) router.replace('/')
}
function cleanup() {
  if (!finished) {
    leaving = true
    clearTimeout(timer)
    window.removeEventListener('keydown', key)
    finished = Promise.allSettled([...screens.map((s) => s.close()), stop()]).then((results) => {
      if (results.some((s) => s.status === 'rejected'))
        Notify.create({ type: 'warning', message: label('closeFailed') })
    })
  }
  return finished
}
onBeforeRouteLeave(async () => {
  if (leaving || fault.value) return true
  if (blocked.value) return false
  blocked.value = true
  const ok = await new Promise((resolve) =>
    Dialog.create({
      title: label('end'),
      message: label('exitQuestion'),
      dark: true,
      ok: { label: label('end'), color: 'negative', noCaps: true },
      cancel: { label: t('common.cancel'), flat: true, noCaps: true },
    })
      .onOk(() => resolve(true))
      .onDismiss(() => resolve(false)),
  )
  if (!ok) {
    blocked.value = false
    show()
    return false
  }
  await cleanup()
  return true
})
onMounted(async () => {
  if (!plan) return
  window.addEventListener('keydown', key)
  try {
    await start()
    show()
    for (const screen of screens) {
      if (leaving) return
      await screen.start()
    }
  } catch {
    fault.value = 'unsupported'
    await cleanup()
  }
})
onBeforeUnmount(() => {
  if (plan) void cleanup()
})
</script>

<style scoped>
.couch-wall {
  position: fixed;
  inset: 0;
  background: #050505;
  color: #fff;
  isolation: isolate;
}
.native-wall {
  background: transparent;
}
.seat {
  position: absolute;
  overflow: hidden;
  container-type: size;
}
.controls {
  pointer-events: none;
}
.controls .seat-actions {
  pointer-events: auto;
}
.seat video {
  height: 100%;
  width: 100%;
  object-fit: contain;
  display: block;
}
header {
  display: flex;
  position: absolute;
  top: max(env(safe-area-inset-top), 8px);
  right: max(env(safe-area-inset-right), 10px);
  gap: 10px;
  padding: 5px;
  border-radius: 26px;
  background: #0b0b0bdd;
}
.seat-status {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  text-align: center;
  padding: clamp(6px, 3cqw, 20px);
  background: #101010;
  box-shadow: inset 0 0 0 1px #ffffff18;
  overflow: auto;
  line-height: 1.28;
}
.seat-status small {
  max-width: 320px;
}
.seat-status strong {
  overflow-wrap: anywhere;
  max-width: 95%;
}
.seat-actions {
  position: absolute;
  bottom: max(10px, env(safe-area-inset-bottom));
  left: 50%;
  transform: translateX(-50%);
  width: min(310px, 95%);
  border-radius: 16px;
  background: #080808e8;
  border: 1px solid #ffffff24;
  padding: 8px 14px;
}
.code {
  font-size: clamp(14px, 8cqw, 32px);
  letter-spacing: 0.08em;
  font-weight: 700;
  line-height: 1.8;
}
.player-number {
  display: grid;
  place-items: center;
  min-width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--q-primary);
  font-weight: bold;
}
@container (height < 230px) {
  .seat-status {
    font-size: 12px;
  }
  .seat-actions {
    padding: 3px 8px;
    bottom: 2px;
    max-height: calc(100% - 4px);
    overflow: auto;
  }
}
</style>
