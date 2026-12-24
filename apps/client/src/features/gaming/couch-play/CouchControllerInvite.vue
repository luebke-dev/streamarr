<template>
  <div class="invite-panel" role="dialog" aria-modal="true" :aria-label="label('addPhone')">
    <div class="row no-wrap items-center q-mb-sm">
      <q-icon name="mdi-cellphone-wireless" size="24px" class="q-mr-sm" />
      <strong class="col text-subtitle1 text-weight-medium">{{ label('addPhone') }}</strong>
      <q-btn
        round
        dense
        flat
        icon="mdi-close"
        class="cancel-exit"
        :aria-label="t('auth.qrClose')"
        @click="$emit('close')"
      />
    </div>
    <div class="invite-grid">
      <div class="scan-panel">
        <template v-if="invite && seconds">
          <canvas ref="canvas" :aria-label="label('scanPhone')" />
          <small role="timer">{{ label('phoneLifetime', { seconds }) }}</small>
        </template>
        <q-spinner v-else-if="busy === 'open'" size="30px" />
        <q-btn
          v-else
          no-caps
          outline
          icon="mdi-qrcode"
          :label="label('phoneRenew')"
          @click="open"
        />
      </div>
      <div class="approvals">
        <p v-if="!requests.length" class="text-grey-4 q-mb-sm">{{ label('phoneHow') }}</p>
        <p v-else class="text-grey-4 q-mb-sm">{{ label('phoneCheck') }}</p>
        <div class="pending" aria-live="polite">
          <div v-for="guest in requests" :key="guest.id" class="request-row">
            <div class="row items-center no-wrap">
              <strong class="col"
                ><bdi>{{ guest.name }}</bdi></strong
              >
              <span class="pin">{{ guest.pin }}</span>
            </div>
            <div class="row items-center q-gutter-xs">
              <q-btn
                v-for="slot in free"
                :key="slot.seat"
                no-caps
                unelevated
                color="primary"
                icon="mdi-check"
                :label="'P' + slot.seat"
                :aria-label="label('phoneAllow', { name: guest.name, n: slot.seat })"
                class="allow"
                :data-seat="slot.seat"
                :disable="!!busy"
                @click="answer(guest, slot)"
              />
              <span v-if="!free.length" class="text-caption text-grey-4">{{
                label('phoneFull')
              }}</span>
              <q-space />
              <q-btn
                flat
                no-caps
                dense
                class="deny"
                color="red-3"
                :label="label('phoneDeny')"
                :disable="!!busy"
                @click="answer(guest)"
              />
            </div>
          </div>
        </div>
        <p v-if="problem" role="alert" class="q-my-sm text-orange-3">{{ label(problem) }}</p>
        <div class="slots">
          <div v-for="slot in slots" :key="slot.seat" class="phone-slot">
            <q-icon
              :name="slot.connected ? 'mdi-cellphone-check' : 'mdi-controller'"
              :color="slot.connected ? 'positive' : 'grey-5'"
              size="21px"
            />
            <span class="col">{{ label('player', { n: slot.seat }) }}</span>
            <q-btn
              v-if="slot.connected"
              flat
              dense
              no-caps
              icon="mdi-link-off"
              class="disconnect"
              :disable="!!busy"
              :label="label('phoneDisconnect')"
              @click="disconnect(slot)"
            />
            <small v-else>{{
              label(!slot.ready ? 'phoneNotReady' : slot.reserved ? 'phoneJoining' : 'phoneFree')
            }}</small>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
<script setup>
import { computed, ref, onBeforeUnmount, onMounted, shallowRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { controllerLink } from 'src/features/gaming/couch-play/couchController'
import { couchScreen } from 'src/features/gaming/sessions/coordinatorService'
import { renderQr } from 'src/shared/utils/qrCanvas'

const props = defineProps({
  target: { type: Object, required: true },
  screens: Array,
  count: { type: Number, default: 1 },
})
defineEmits(['close'])
const { t } = useI18n()
const label = (key, values) => t('party.couch.' + key, values)
const busy = ref(''),
  status = shallowRef([]),
  canvas = ref(null),
  invite = ref(null),
  seconds = ref(0),
  problem = ref('')
const requests = ref([])
const targets = computed(() => props.screens || [props.target])
const slots = computed(() =>
  Array.from({ length: props.screens?.length || props.count }, (_, i) => {
    const index = props.screens ? i : 0
    const player = props.screens ? 1 : i + 1
    const info = status.value[index]
    return {
      seat: i + 1,
      target: targets.value[index],
      player,
      ready: !!targets.value[index] && info?.controllers >= player,
      connected: info?.connected?.includes(player),
      reserved: info?.reserved?.includes(player),
    }
  }),
)
const free = computed(() => slots.value.filter((s) => s.ready && !s.connected && !s.reserved))
const request = (target, action, body = {}) =>
  couchScreen('controller', { ...target, action, ...body })
let disposed = false,
  checking = false,
  refresh,
  clock,
  render,
  version = 0
function clear() {
  render?.abort()
  clearInterval(clock)
  requests.value = []
  invite.value = null
}
function cancel() {
  if (invite.value) void request(props.target, 'close', { lobby_id: invite.value }).catch(() => {})
  clear()
}
async function check() {
  if (disposed || busy.value || checking) return
  checking = true
  const revision = version
  try {
    const next = await Promise.all(
      targets.value.map((target) => (target ? request(target, 'status').catch(() => null) : null)),
    )
    if (disposed || revision !== version) return
    status.value = next
    const host = next.find((_, i) => targets.value[i]?.session_id === props.target.session_id)
    if (!host) {
      requests.value = []
      problem.value = 'phoneUnavailable'
      return
    }
    if (problem.value === 'phoneUnavailable') problem.value = ''
    if (invite.value && host.lobby_id !== invite.value) {
      clear()
      problem.value = 'phoneExpired'
    }
    requests.value = invite.value ? host.pending || [] : []
  } finally {
    checking = false
  }
}
async function update(action, operation) {
  if (disposed || busy.value) return
  busy.value = action
  version++
  problem.value = ''
  try {
    await operation()
  } catch {
    problem.value = action === 'open' ? 'phoneUnavailable' : 'phoneConflict'
    if (action === 'open') cancel()
  } finally {
    busy.value = ''
    void check()
  }
}
function open() {
  return update('open', async () => {
    const start = Date.now()
    const result = await request(props.target, 'open')
    invite.value = result.lobby_id
    if (disposed) return cancel()
    function tick() {
      seconds.value = Math.max(0, result.expires_in - Math.floor((Date.now() - start) / 1000))
      if (!seconds.value) clear()
    }
    clock = setInterval(tick, 1000)
    tick()
    render = new AbortController()
    await renderQr(canvas, controllerLink(result), render.signal)
  })
}
function answer(guest, slot) {
  if (!invite.value) return
  const body = { lobby_id: invite.value, request_id: guest.id }
  return update('answer', async () => {
    if (slot) {
      await request(slot.target, 'approve', {
        ...body,
        source_id: props.target.session_id,
        player: slot.player,
        seat: slot.seat,
      })
    } else {
      await request(props.target, 'deny', body)
    }
    requests.value = requests.value.filter((g) => g.id !== guest.id)
  })
}
function disconnect(slot) {
  return update('disconnect', () => request(slot.target, 'disconnect', { player: slot.player }))
}
onMounted(() => {
  void open()
  refresh = setInterval(check, 1500)
})
onBeforeUnmount(() => {
  disposed = true
  clearInterval(refresh)
  cancel()
})
</script>
<style scoped>
.invite-panel {
  width: min(744px, 94vw);
  max-width: 94vw !important;
  max-height: 94dvh;
  overflow: auto;
  color: #fff;
  background: #10141c;
  border: 1px solid #ffffff29;
  box-shadow: 0 12px 40px #0007;
  padding: 18px;
  border-radius: 20px;
}
.invite-grid {
  display: grid;
  grid-template-columns: min(42%, 290px) minmax(0, 1fr);
  gap: 20px;
  align-items: start;
}
.scan-panel {
  display: grid;
  justify-items: center;
  gap: 8px;
  align-content: center;
  min-height: 120px;
}
canvas {
  display: block;
  width: 100%;
  height: auto;
  aspect-ratio: 1;
  border-radius: 12px;
  background: white;
}
small,
.pin {
  font-variant-numeric: tabular-nums;
  color: #a9d8ff;
}
.pin {
  font-size: 18px;
  letter-spacing: 0.1em;
  margin-inline-start: 8px;
}
.pending {
  max-height: min(32dvh, 310px);
  overflow: auto;
}
.request-row {
  padding: 10px 12px;
  background: #1a2535;
  border-radius: 12px;
  margin-bottom: 8px;
  display: grid;
  gap: 8px;
}
.request-row strong {
  overflow-wrap: anywhere;
  min-width: 0;
}
.phone-slot {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 4px 2px;
  min-height: 44px;
  border-top: 1px solid #ffffff24;
}
.allow {
  padding: 5px 9px;
  border-radius: 9px;
}
.allow :deep(.q-icon) {
  font-size: 17px;
  margin-inline-end: 4px;
}
@media (max-width: 620px) and (orientation: portrait) {
  .invite-panel {
    padding: 14px;
  }
  .invite-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }
  canvas {
    width: min(100%, 260px);
  }
}
@media (max-height: 490px) and (orientation: landscape) {
  .invite-panel {
    padding: 8px 14px;
  }
  .invite-grid {
    grid-template-columns: min(41%, max(195px, 68dvh)) minmax(0, 1fr);
    gap: 14px;
  }
  .pending {
    max-height: 45dvh;
  }
}
</style>
