<template>
  <q-dialog
    aria-labelledby="update-heading"
    aria-describedby="update-confirmation"
    :model-value="visible"
    :persistent="installing"
    @update:model-value="
      (value) => {
        if (!value) updates.later()
      }
    "
  >
    <q-card class="desktop-update-dialog">
      <q-card-section>
        <div class="row items-center no-wrap">
          <q-icon class="q-mr-sm" name="mdi-check-decagram-outline" color="primary" size="32px" />
          <h2 id="update-heading" class="text-h6 q-ma-none">
            {{ t('desktopUpdates.ready', { version: updates.version }) }}
          </h2>
        </div>
        <p id="update-confirmation" class="q-mt-md q-mb-none text-body2">
          {{ t('desktopUpdates.confirm') }}
        </p>
        <div v-if="updates.issue" role="alert" class="text-warning q-mt-md">
          {{ t('desktopUpdates.' + installIssue) }}
        </div>
      </q-card-section>
      <q-card-actions align="right" class="q-px-md q-pb-md">
        <q-btn
          flat
          no-caps
          autofocus
          :disable="installing"
          :label="t('desktopUpdates.later')"
          @click="updates.later()"
        />
        <q-btn
          unelevated
          no-caps
          color="primary"
          icon="mdi-restart"
          :loading="installing"
          :disable="updates.playback"
          :label="t('desktopUpdates.install')"
          @click="updates.install()"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { useVideoPlayerStore } from 'src/features/playback/videoPlayer'
import { useDesktopUpdates } from 'src/features/desktop/desktopUpdates'

const { t } = useI18n()
const auth = useAuthStore()
const updates = useDesktopUpdates()
const audio = useAudioPlayerStore()
const video = useVideoPlayerStore()
const route = useRoute()
const installing = computed(() => updates.status === 'installing')
const installIssue = computed(() => {
  if (updates.issue === 'busy') return 'busy'
  if (updates.issue === 'offline') return 'error'
  return 'installFailed'
})
const foreground = ref(!document.hidden)
const visible = computed(
  () => installing.value || (updates.confirm && !updates.playback && foreground.value),
)

let timer
function schedule() {
  clearTimeout(timer)
  if (
    !updates.connected ||
    updates.playback ||
    !updates.automatic ||
    updates.pending ||
    updates.confirm ||
    !navigator.onLine
  )
    return
  const delay = Math.max(5000, updates.nextCheck - Date.now())
  timer = setTimeout(() => updates.checkIfDue(), delay)
}
function visibility() {
  foreground.value = !document.hidden
}
watch(
  () => auth.isLoggedIn && !auth.serverUnavailable,
  (active) => updates.connection(active),
  { immediate: true, flush: 'sync' },
)
watch(
  () => route.name === 'play' || audio.isPlaying || video.isPlaying || !!video.sessionId,
  (active) => {
    updates.playback = active
  },
  { immediate: true, flush: 'sync' },
)
watch(
  () => [
    updates.connected,
    updates.playback,
    updates.automatic,
    updates.pending,
    updates.confirm,
    updates.nextCheck,
  ],
  schedule,
)
onMounted(() => {
  document.addEventListener('visibilitychange', visibility)
  window.addEventListener('online', schedule)
  window.addEventListener('offline', schedule)
  schedule()
})
onBeforeUnmount(() => {
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', visibility)
  window.removeEventListener('online', schedule)
  window.removeEventListener('offline', schedule)
})
</script>

<style scoped>
.desktop-update-dialog {
  width: min(440px, 94vw);
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 16px;
}
</style>
