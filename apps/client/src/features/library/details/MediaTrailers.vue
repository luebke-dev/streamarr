<template>
  <q-btn
    v-if="state"
    outline
    color="grey-7"
    icon="mdi-movie-open-play-outline"
    size="md"
    :aria-label="t('trailersPage.watch')"
    :disable="open"
    @click="watch"
  >
    <q-tooltip>{{ t('trailersPage.watch') }}</q-tooltip>
  </q-btn>
  <q-dialog :model-value="open" @update:model-value="close">
    <q-card v-if="open" flat dark class="trailer-player">
      <q-bar>
        <span>{{ t('trailersPage.watch') }}</span>
        <q-space />
        <q-btn flat round dense icon="mdi-close" :aria-label="t('common.close')" @click="close" />
      </q-bar>
      <video v-if="url" :src="url" controls playsinline autoplay @error="failed" @ended="close" />
      <div v-else class="column flex-center q-gutter-sm q-pa-xl" role="status">
        <q-spinner size="36px" />
        <span>{{ t('trailersPage.preparing') }}</span>
      </div>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { onBeforeUnmount, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { getTrailerPlayback, playTrailer } from 'src/features/library/mediaService'
import { getDirectFileUrl } from 'src/features/playback/usePlay'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'

const props = defineProps({ itemGuid: { type: String, required: true } })
const { t } = useI18n()
const q = useQuasar()
const state = ref(null)
const url = ref('')
const open = ref(false)
let request

function close() {
  request?.abort()
  request = null
  open.value = false
  url.value = ''
}

function failed() {
  if (open.value) q.notify({ type: 'negative', message: t('trailersPage.unavailable') })
  close()
}

async function watch() {
  if (request) return
  const controller = new AbortController()
  request = controller
  open.value = true
  try {
    const playback = await playTrailer(props.itemGuid, controller.signal)
    if (controller.signal.aborted) return
    if (playback.status === 'ready' && playback.token) {
      url.value = getDirectFileUrl(playback.token)
    } else if (playback.status !== 'preparing') {
      failed()
    }
  } catch {
    if (!controller.signal.aborted) failed()
  } finally {
    if (request === controller) request = null
  }
}

async function refresh() {
  const controller = new AbortController()
  request = controller
  try {
    const next = await getTrailerPlayback(props.itemGuid, controller.signal)
    if (controller.signal.aborted) return
    state.value = next
    if (!open.value) return
    if (next === 'ready') {
      request = null
      await watch()
    } else if (next !== 'preparing') {
      failed()
    }
  } catch {
    if (!controller.signal.aborted) failed()
  } finally {
    if (request === controller) request = null
  }
}

onBeforeUnmount(close)
usePageRefresh(() => open.value && refresh(), 2500, {
  immediate: true,
  enabled: () => !request && !url.value,
  onShow: refresh,
  pause: close,
})
</script>

<style scoped>
.trailer-player {
  background: #000;
  width: min(96vw, 1152px);
  max-width: 96vw;
}
video {
  display: block;
  width: 100%;
  max-height: 82dvh;
  aspect-ratio: 16 / 9;
}
</style>
