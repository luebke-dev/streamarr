<template>
  <div class="text-center column items-center no-wrap full-width" style="max-width: 220px">
    <template v-if="!problem && !result">
      <canvas ref="canvas" class="full-width" style="border-radius: 10px" />
      <strong class="text-h5 q-mt-sm" style="letter-spacing: 0.15em">{{ code }}</strong>
      <div class="text-caption text-grey-4">{{ $t('auth.deviceQrSubtitle') }}</div>
      <div class="text-caption q-mt-sm">{{ $t('auth.qrRemaining', { seconds }) }}</div>
    </template>
    <template v-else-if="problem">
      <p role="alert">{{ $t('auth.' + problem) }}</p>
      <q-btn flat no-caps icon="mdi-refresh" :label="$t('auth.qrRetry')" @click="start" />
    </template>
    <template v-else>
      <p class="text-body2" style="overflow-wrap: anywhere; max-width: 100%">{{ result.server }}</p>
      <q-btn
        unelevated
        color="primary"
        no-caps
        :loading="busy"
        :label="$t('auth.qrSignIn')"
        @click="accept"
      />
    </template>
  </div>
</template>
<script setup>
import { onMounted, onBeforeUnmount, ref, nextTick } from 'vue'
import { createPairing, pollLocalPairing, pollPairing } from 'src/services/qrPairing'
import { isAndroidApp, isDesktopApp } from 'src/utils/desktopPlatform'
import { getConfiguredServerUrl } from 'src/utils/authStorage'
const props = defineProps({ login: { type: Function, required: true } })
const problem = ref(''),
  canvas = ref(null),
  code = ref(''),
  seconds = ref(120),
  result = ref(null),
  busy = ref(false)
let ctrl, clock, timer, expiry
function stop() {
  ctrl?.abort()
  clearInterval(clock)
  clearTimeout(timer)
}
function fail(reason) {
  stop()
  result.value = null
  problem.value = reason
}
async function accept() {
  if (!result.value || busy.value) return
  if (Date.now() >= expiry) return fail('qrExpired')
  busy.value = true
  clearTimeout(timer)
  try {
    await props.login(result.value)
  } catch {
    fail('qrError')
  } finally {
    busy.value = false
  }
}
async function start() {
  stop()
  ctrl = new AbortController()
  const signal = ctrl.signal
  problem.value = ''
  code.value = ''
  seconds.value = 120
  try {
    const pair = await createPairing()
    const { default: QR } = await import('qrcode')
    await nextTick()
    if (signal.aborted) return
    await QR.toCanvas(canvas.value, pair.qr, { width: 440, margin: 4 })
    if (signal.aborted) return
    // qrcode also sets inline CSS dimensions. Keep the high-resolution bitmap,
    // but let the available column width determine its square display size.
    canvas.value.style.removeProperty('width')
    canvas.value.style.removeProperty('height')
    code.value = pair.code
    expiry = pair.expires
    clock = setInterval(() => {
      seconds.value = Math.max(0, Math.ceil((expiry - Date.now()) / 1000))
      if (!seconds.value) fail('qrExpired')
    }, 1000)
    const native = isAndroidApp() || isDesktopApp()
    const known = getConfiguredServerUrl(window.location.origin).replace(/\/+$/, '')
    const receive = !native && known === window.location.origin ? pollLocalPairing : pollPairing
    let failures = 0
    async function poll() {
      if (signal.aborted) return
      if (!document.hidden) {
        try {
          const answer = await receive(pair, signal)
          if (signal.aborted) return
          failures = 0
          if (answer) {
            if (answer.server !== known && !native) return fail('qrMismatch')
            clearInterval(clock)
            result.value = answer
            if (answer.server === known) await accept()
            else timer = setTimeout(() => fail('qrExpired'), expiry - Date.now())
            return
          }
        } catch {
          if (signal.aborted) return
          if (++failures >= 3) return fail('qrError')
        }
      }
      timer = setTimeout(poll, 2500)
    }
    timer = setTimeout(poll, 2000)
  } catch {
    if (!signal.aborted) fail('qrError')
  }
}
onMounted(start)
onBeforeUnmount(stop)
</script>
