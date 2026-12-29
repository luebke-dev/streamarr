<template>
  <q-btn
    :round="deviceLogin"
    flat
    no-caps
    align="left"
    icon="mdi-qrcode-scan"
    v-bind="$attrs"
    :class="!deviceLogin ? 'full-width' : 'scan-button'"
    :label="!deviceLogin ? $t('party.couch.usePhone') : undefined"
    :aria-label="$t(!deviceLogin ? 'party.couch.usePhone' : 'auth.qrScan')"
    @click="open = true"
  >
    <q-tooltip v-if="deviceLogin">{{ $t('auth.qrScan') }}</q-tooltip>
  </q-btn>
  <q-dialog v-model="open" @show="scan" @before-hide="stop">
    <q-card dark style="width: 390px; max-width: 94vw">
      <q-card-section>
        <div class="text-h6">{{ $t(!deviceLogin ? 'party.couch.scanPhone' : 'auth.qrScan') }}</div>
        <div v-if="message" role="status" class="q-mt-sm">{{ $t(message) }}</div>
        <template v-else-if="pair">
          <div class="text-center q-my-md text-h4" style="letter-spacing: 0.15em">
            {{ pair.code }}
          </div>
          <p>{{ $t('auth.qrWarning') }}</p>
        </template>
        <div v-else class="viewfinder q-mt-md">
          <video v-show="!detected" ref="video" playsinline muted autoplay />
          <svg v-if="!detected" class="guide" viewBox="0 0 100 100" aria-hidden="true">
            <path
              d="M3 19V9Q3 3 9 3H19 M81 3H91Q97 3 97 9V19 M97 81V91Q97 97 91 97H81 M19 97H9Q3 97 3 91V81"
            />
          </svg>
          <canvas v-show="detected" ref="snapshot" aria-hidden="true" />
        </div>
      </q-card-section>
      <q-card-actions align="right">
        <q-btn v-close-popup flat no-caps :label="$t('auth.qrClose')" />
        <q-btn
          v-if="pair && !message"
          unelevated
          no-caps
          color="primary"
          :loading="busy"
          :label="$t('auth.qrApprove')"
          @click="approve"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { useMediaCapture, stopCapture } from 'src/platform/mediaCapture'
import { ref, shallowRef } from 'vue'
import { approveDevicePairing } from 'src/shared/devices/deviceApi'
import { getServerUrl } from 'src/platform/authStorage'
import { parsePairing, deliverPairing, pairingServer } from 'src/shared/devices/qrPairing'
import { useRouter } from 'vue-router'
import { openController, readControllerLink } from 'src/features/gaming/couch-play/couchController'
defineOptions({ inheritAttrs: false })
const props = defineProps({ deviceLogin: Boolean })
const router = useRouter()
const emit = defineEmits(['approved', 'controller'])
const open = ref(false),
  busy = ref(false),
  video = ref(null),
  snapshot = ref(null),
  detected = ref(false),
  pair = shallowRef(null),
  message = ref('')
let camera, timer, ctrl
function release() {
  clearTimeout(timer)
  stopCapture(camera)
  camera = null
  if (video.value) video.value.srcObject = null
}
function stop() {
  ctrl?.abort()
  detected.value = false
  release()
  pair.value = null
  message.value = ''
  busy.value = false
}
const capture = useMediaCapture(() => {
  open.value = false
  stop()
})
// Draw on the decoded frame itself so a tilted code stays aligned even when
// the preview is letterboxed or the camera moves during validation.
function outline(ctx, location, valid) {
  const { topLeftCorner, topRightCorner, bottomRightCorner, bottomLeftCorner } = location
  const width = Math.max(2, Math.min(ctx.canvas.width, ctx.canvas.height) / 85)
  ctx.beginPath()
  ctx.moveTo(topLeftCorner.x, topLeftCorner.y)
  for (const point of [topRightCorner, bottomRightCorner, bottomLeftCorner]) {
    ctx.lineTo(point.x, point.y)
  }
  ctx.closePath()
  ctx.lineJoin = 'round'
  ctx.lineWidth = width * 1.65
  ctx.strokeStyle = '#071628bb'
  ctx.stroke()
  ctx.lineWidth = width
  ctx.strokeStyle = valid ? '#52ffad' : '#ff747f'
  ctx.fillStyle = valid ? '#52ffad33' : '#ff747f33'
  ctx.fill()
  ctx.stroke()
}

async function scan() {
  ctrl = new AbortController()
  const signal = ctrl.signal
  try {
    const { default: decode } = await import('jsqr')
    if (signal.aborted) return
    const stream = await capture({
      video: { facingMode: { ideal: 'environment' } },
      audio: false,
    })
    if (signal.aborted) {
      stopCapture(stream)
      return
    }
    camera = stream
    const player = video.value
    player.srcObject = camera
    await player.play()
    if (signal.aborted) return
    const canvas = snapshot.value
    const ctx = canvas.getContext('2d', { willReadFrequently: true })
    const deadline = Date.now() + 120000
    async function frame() {
      if (signal.aborted) return
      try {
        if (document.hidden || Date.now() > deadline) throw new Error()
        if (player.videoWidth && player.readyState >= 2) {
          const scale = Math.min(1, 800 / Math.max(player.videoWidth, player.videoHeight))
          const w = (canvas.width = Math.round(player.videoWidth * scale))
          const h = (canvas.height = Math.round(player.videoHeight * scale))
          ctx.drawImage(player, 0, 0, w, h)
          const qr = decode(ctx.getImageData(0, 0, w, h).data, w, h, {
            inversionAttempts: 'dontInvert',
          })
          if (qr) {
            release()
            // Controller invitations stay local. Only the signed-in profile
            // scanner accepts a device sign-in challenge, and approval is explicit.
            const lobby = readControllerLink(qr.data)
            const login =
              !lobby && props.deviceLogin ? await parsePairing(qr.data).catch(() => null) : null
            if (signal.aborted) return
            outline(ctx, qr.location, !!(lobby || login))
            detected.value = true
            timer = setTimeout(() => {
              if (signal.aborted) return
              detected.value = false
              if (lobby) {
                open.value = false
                emit('controller')
                void openController(router, lobby)
              } else if (login) pair.value = login
              else message.value = 'auth.qrInvalid'
            }, 800)
            return
          }
        }
        timer = setTimeout(frame, 180)
      } catch {
        if (!signal.aborted) {
          release()
          message.value = 'auth.qrInvalid'
        }
      }
    }
    await frame()
  } catch {
    if (!signal.aborted) {
      release()
      message.value = 'auth.qrCamera'
    }
  }
}
async function approve() {
  const signal = ctrl.signal
  const pending = pair.value
  if (!props.deviceLogin || !pending || busy.value) return
  busy.value = true
  try {
    if (Date.now() >= pending.expires) {
      message.value = 'auth.qrExpired'
      return
    }
    const server = pairingServer(getServerUrl(window.location.origin))
    const grant = await approveDevicePairing(pending, signal)
    if (signal.aborted) return
    await deliverPairing(pending, server, grant, signal)
    if (!signal.aborted) {
      message.value = 'auth.qrApproved'
      emit('approved')
    }
  } catch (error) {
    if (!signal.aborted) {
      message.value = error.response?.status === 403 ? 'auth.qrLinkRequired' : 'auth.qrError'
    }
  } finally {
    if (!signal.aborted) {
      busy.value = false
      pair.value = null
    }
  }
}
</script>

<style scoped>
.viewfinder {
  position: relative;
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: 12px;
  background: #000;
}
.viewfinder video,
.viewfinder canvas {
  display: block;
  width: 100%;
  max-height: 50vh;
  object-fit: contain;
}
.guide {
  position: absolute;
  width: 72%;
  height: 72%;
  fill: none;
  stroke: white;
  stroke-width: 1.6;
  stroke-linecap: round;
  filter: drop-shadow(0 1px 3px #000b);
  pointer-events: none;
}
.scan-button {
  flex: none;
  min-width: 44px;
  min-height: 44px;
}
</style>
