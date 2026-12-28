<template>
  <q-dialog :model-value="true" maximized persistent @hide="emit('close')">
    <q-card class="bg-black text-white column no-wrap" ref="container">
      <q-toolbar class="bg-grey-10 private-toolbar">
        <q-icon name="mdi-shield-lock-outline" size="sm" />
        <q-toolbar-title class="text-body2">
          {{ t('installations.phase.' + job.phase) }} · {{ job.game_title }}
          <div v-if="job.phase === 'manual'" class="text-caption ellipsis">
            {{ t('installations.target', { path: destination(job) }) }}
          </div>
        </q-toolbar-title>
        <q-btn
          round
          flat
          icon="mdi-keyboard"
          :disable="!streaming"
          :aria-label="t('installations.keyboard')"
          @click="keyboard = !keyboard"
        />
        <q-btn
          no-caps
          flat
          icon="mdi-close"
          :aria-label="t('installations.disconnect')"
          :label="$q.screen.lt.sm ? '' : t('installations.disconnect')"
          @click="emit('close')"
        />
      </q-toolbar>
      <div class="col relative-position bg-black">
        <video
          autoplay
          playsinline
          ref="video"
          tabindex="0"
          class="absolute-full full-width full-height"
        />
        <TouchTrackpad
          v-if="$q.platform.has.touch && streaming && !keyboard"
          @move="stream.moveMouse"
          @button="stream.mouseButton"
        />
        <TouchKeyboard
          v-if="streaming && keyboard"
          :fixed-layout="keyboardLayout"
          @key="stream.key"
          @close="keyboard = false"
        />
        <div v-if="error || status === 'error'" role="alert" class="absolute-center text-center">
          <p>{{ t('installations.connectionFailed') }}</p>
          <q-btn
            no-caps
            color="primary"
            :label="t('installations.reconnect')"
            @click="emit('retry')"
          />
        </div>
        <div v-else-if="!streaming" class="absolute-center text-center">
          <q-spinner size="lg" class="q-mb-sm" />
          <div role="status">{{ t('installations.connecting') }}</div>
        </div>
        <q-btn
          v-else-if="blocked"
          class="absolute-center"
          color="primary"
          icon="mdi-play"
          :label="t('installations.view')"
          @click="play"
        />
      </div>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { ref, onBeforeUnmount, onMounted, nextTick } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCoordinatorStreaming } from 'src/features/gaming/streaming/useCoordinatorStreaming'
import TouchKeyboard from 'src/features/gaming/controllers/TouchKeyboard.vue'
import TouchTrackpad from 'src/features/gaming/controllers/TouchTrackpad.vue'
import { readBuild, sessionTicket } from './installationService'
import { destination } from './buildForms'
const props = defineProps({ job: { type: Object, required: true } })
const emit = defineEmits(['close', 'retry'])
const { t } = useI18n()
const video = ref(null)
const container = ref(null)
const error = ref(false)
const blocked = ref(false)
const keyboard = ref(false)
const keyboardLayout = ref('us')
let closed = false

async function ticket(sid) {
  let data
  const job = props.job
  try {
    data = await sessionTicket(job)
  } catch (e) {
    if (e.response?.status !== 409) throw e
    const fresh = await readBuild(job.id)
    if (
      closed ||
      job.attempt !== fresh.attempt ||
      fresh.phase !== job.phase ||
      !fresh.owns_session ||
      fresh.agent
    )
      throw e
    data = await sessionTicket(fresh)
  }
  if (closed || (sid && data.session_id !== sid)) throw new Error('setup session changed')
  return data
}
const stream = useCoordinatorStreaming({
  attached: true,
  quality: ref({ fps: 30, bitrate: 5, adaptive: false }),
  renewTicket: ticket,
  nativeMouse: () => ({ relative: false }),
  onDetached: () => {
    error.value = true
  },
  onAutoplayBlocked: () => {
    blocked.value = true
  },
  inputBlocked: () => closed || error.value,
})
const { streaming, status } = stream
async function play() {
  try {
    await video.value.play()
    blocked.value = false
  } catch {
    error.value = true
  }
}
onMounted(async () => {
  try {
    const data = await ticket()
    keyboardLayout.value = data.keyboard_layout || 'us'
    await nextTick()
    if (closed) return
    if (!video.value) throw new Error('missing video')
    stream.bindInput(video.value, container.value.$el)
    stream.connectWebSocket(data.session_id, data.ws_ticket, data.ice_servers, data.websocket_url, [
      'h264',
    ])
  } catch {
    if (!closed) error.value = true
  }
})
onBeforeUnmount(() => {
  closed = true
})
</script>
<style scoped>
video {
  object-fit: contain;
  outline: none;
}
.private-toolbar {
  padding-top: env(safe-area-inset-top);
}
</style>
