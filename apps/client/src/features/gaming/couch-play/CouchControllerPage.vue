<template>
  <main class="controller-screen" data-tv-shell>
    <PhoneGamepad
      v-if="seat"
      :player="seat.screen"
      :android="android"
      :game-id="seat.media_id"
      :temporary="!personal"
      @contextmenu.prevent
      @input="send"
      @exit="leave"
    />
    <div v-else class="state">
      <section class="join-card">
        <div class="brand"><q-icon name="mdi-controller" size="24px" />Streamarr</div>
        <h1>{{ label('usePhone') }}</h1>
        <form v-if="lobby && mode === 'form'" @submit.prevent="join">
          <div class="server" dir="ltr">
            <q-icon name="mdi-server" size="18px" /><bdi>{{ lobby.origin }}</bdi>
          </div>
          <p>{{ label(personal ? 'phoneInfo' : 'phoneGuest') }}</p>
          <q-input
            v-model="name"
            outlined
            dark
            :label="label('phoneName')"
            input-style="font-size:16px"
            autocomplete="off"
            name="nickname"
            autocapitalize="words"
            maxlength="32"
            :disable="mode !== 'form'"
          />
          <p v-if="problem" role="alert" class="text-orange-3">{{ label(problem) }}</p>
          <q-btn
            type="submit"
            class="full-width q-mt-md join-button"
            no-caps
            unelevated
            color="primary"
            icon="mdi-controller"
            :disable="!name.trim()"
            :label="label('phoneJoin')"
          />
          <q-btn
            v-if="!lobby.app"
            class="open-app full-width q-mt-sm"
            no-caps
            flat
            icon="mdi-cellphone-arrow-down"
            :label="label('phoneApp')"
            @click="openApp"
          />
          <p v-if="showFallback" role="status">{{ label('phoneBrowser') }}</p>
        </form>
        <div v-else role="status" aria-live="polite">
          <template v-if="mode === 'waiting'">
            <div class="request-name">
              <bdi>{{ name.trim() }}</bdi>
            </div>
            <strong class="pin">{{ pin }}</strong>
            <p>{{ label('phoneWait') }}</p>
          </template>
          <template v-else-if="mode === 'asking' || mode === 'joining'">
            <q-spinner color="primary" size="32px" />
            <p>{{ label('phoneJoining') }}</p>
          </template>
          <p v-else>{{ label(problem || 'phoneExpired') }}</p>
          <q-btn
            v-if="mode === 'asking' || mode === 'waiting'"
            flat
            no-caps
            :label="t('playPage.cancel')"
            @click="cancel"
          />
        </div>
        <q-btn
          v-if="lobby?.app"
          flat
          no-caps
          icon="mdi-arrow-left"
          :label="label('back')"
          @click="leave"
        />
      </section>
    </div>
  </main>
</template>
<script setup>
import { computed, shallowRef, ref, onBeforeUnmount, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import {
  connectController,
  requestController,
  takeController,
  isOwnControllerServer,
  controllerAppLink,
} from 'src/features/gaming/couch-play/couchController'
import { isAndroidApp } from 'src/platform/runtime'
import PhoneGamepad from 'src/features/gaming/couch-play/PhoneGamepad.vue'

const router = useRouter()
const { t } = useI18n()
const label = (key) => t('party.couch.' + key)
const auth = useAuthStore()
const lobby = takeController()
const android = Boolean(lobby?.app && isAndroidApp())
const personal = computed(() =>
  Boolean(lobby?.app && auth.isAuthenticated && isOwnControllerServer(lobby.origin)),
)
const name = ref(personal.value ? (auth.user?.first_name || '').slice(0, 32) : '')
const mode = ref(lobby ? 'form' : 'ended')
const seat = shallowRef(null),
  problem = ref(''),
  pin = ref(''),
  showFallback = ref(false)
let connection,
  request,
  wakeLock,
  closed = false

function openApp() {
  showFallback.value = true
  window.location.assign(controllerAppLink(lobby))
}
function cancel() {
  request?.close()
  request = null
  pin.value = ''
  mode.value = 'form'
}
function join() {
  if (!lobby || !name.value.trim() || mode.value !== 'form') return
  mode.value = 'asking'
  problem.value = ''
  try {
    request = requestController(lobby, name.value, {
      waiting(code) {
        pin.value = code
        mode.value = 'waiting'
      },
      approved(grant) {
        request = null
        mode.value = 'joining'
        try {
          connection = connectController(
            grant,
            (info) => {
              mode.value = 'active'
              seat.value = { ...info, screen: grant.screen }
              void keepAwake()
            },
            finish,
          )
        } catch {
          finish()
        }
      },
      failed(key) {
        cancel()
        problem.value = key
      },
    })
  } catch {
    cancel()
    problem.value = 'phoneUnavailable'
  }
}
async function keepAwake() {
  if (!navigator.wakeLock || document.hidden || !seat.value || wakeLock) return
  const lock = await navigator.wakeLock.request('screen').catch(() => null)
  if (!lock) return
  if (!seat.value || closed || document.hidden) return void lock.release().catch(() => {})
  wakeLock = lock
  lock.addEventListener('release', () => {
    if (wakeLock === lock) wakeLock = null
  })
}
function send(state) {
  if (!document.hidden && seat.value) connection?.input(state)
}
function visibility() {
  if (document.hidden) connection?.release()
  else void keepAwake()
}
function finish() {
  closed = true
  problem.value = seat.value ? 'phoneEnded' : 'phoneUnavailable'
  seat.value = null
  mode.value = 'ended'
  if (wakeLock) void wakeLock.release().catch(() => {})
  if (document.fullscreenElement) void document.exitFullscreen?.().catch(() => {})
}
function leave() {
  stop()
  if (lobby?.app) router.back()
}
function stop() {
  if (request) cancel()
  connection?.close()
}
onMounted(() => {
  if (!lobby) return
  window.addEventListener('pagehide', stop)
  document.addEventListener('visibilitychange', visibility)
})
onBeforeUnmount(() => {
  window.removeEventListener('pagehide', stop)
  document.removeEventListener('visibilitychange', visibility)
  stop()
})
</script>
<style scoped>
.controller-screen {
  position: fixed;
  inset: 0;
  overflow: hidden;
  background: radial-gradient(ellipse at 50% 20%, #162536 0%, #090e16 52%, #06080d 100%);
  color: #f5f8fc;
  overscroll-behavior: contain;
}
.state {
  height: 100%;
  overflow: auto;
  display: flex;
  text-align: center;
  padding: max(16px, env(safe-area-inset-top)) 16px max(16px, env(safe-area-inset-bottom));
}
.join-card {
  margin: auto;
  width: min(392px, 100%);
  background: #10141cf5;
  border: 1px solid #ffffff26;
  border-radius: 24px;
  padding: clamp(20px, 5vw, 32px);
  box-shadow: 0 12px 40px #0005;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  letter-spacing: 0.015em;
  font-weight: 600;
  color: #a9d8ff;
}
.state h1 {
  font-size: clamp(21px, 6vw, 27px);
  line-height: 1.2;
  font-weight: 650;
  margin: 12px 0;
}
.server {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 10px 12px;
  background: #080d14;
  border-radius: 12px;
  font-size: 14px;
  overflow-wrap: anywhere;
}
.state p {
  color: #c6d3e2;
  margin: 12px 0 20px;
  line-height: 1.45;
}
.pin {
  font-size: 38px;
  letter-spacing: 0.2em;
  font-variant-numeric: tabular-nums;
  padding-inline-start: 0.2em;
}
.request-name {
  overflow-wrap: anywhere;
  color: #c6d3e2;
}
.join-button,
.open-app {
  min-height: 48px;
  border-radius: 12px;
  font-size: 16px;
}
.open-app {
  color: #a9d8ff;
}
@media (orientation: landscape) and (max-height: 450px) {
  .join-card {
    width: min(580px, 100%);
    padding: 16px 24px;
  }
  .brand {
    display: none;
  }
  .state h1 {
    font-size: 21px;
    margin: 0 0 8px;
  }
  .server {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 10px 12px;
    background: #080d14;
    border-radius: 12px;
    font-size: 14px;
    overflow-wrap: anywhere;
  }
  .state p {
    margin: 8px 0 12px;
  }
}
</style>
