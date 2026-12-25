<template>
  <q-dialog ref="dialogRef" @hide="onDialogHide">
    <q-card class="mix-dialog bg-dark text-white">
      <q-card-section class="row items-center no-wrap q-gutter-x-sm">
        <div class="col">
          <div class="text-h6">{{ t('audioPlayer.mix.' + mode) }}</div>
          <div class="text-body2 text-grey-5">
            {{ t('audioPlayer.mix.' + mode + 'Hint') }}
          </div>
        </div>
        <q-btn
          flat
          round
          icon="mdi-close"
          :aria-label="t('common.close')"
          @click="onDialogCancel"
        />
      </q-card-section>
      <q-linear-progress v-if="loading" indeterminate />
      <q-card-section v-else-if="failed" class="row items-center justify-between q-gutter-sm">
        <span>{{ t('audioPlayer.mix.failed') }}</span>
        <q-btn flat no-caps :label="t('audioPlayer.retry')" @click="load" />
      </q-card-section>
      <q-card-section v-else-if="!mix?.tracks.length" class="text-grey-4">
        {{ t('audioPlayer.mix.empty') }}
      </q-card-section>
      <template v-else>
        <q-card-section class="row items-center no-wrap justify-between q-pt-none">
          <div class="text-caption text-grey-4">
            {{ t('audioPlayer.trackCount', { count: mix.tracks.length }) }}
            <template v-if="mix.source === 'listenbrainz'"> · ListenBrainz</template>
          </div>
          <q-btn
            color="primary"
            icon="mdi-play"
            no-caps
            :label="t('common.listen')"
            :loading="starting"
            @click="start(0)"
          />
        </q-card-section>
        <q-separator dark />
        <q-card-section class="mix-scroll q-pa-sm">
          <MusicTrackList
            ranked
            :tracks="mix.items"
            :format-track-duration="formatTrackDuration"
            :active-song="player.currentTrack?.guid"
            :can-queue="canQueue"
            @play-track="start(mix.items.indexOf($event))"
            @view-child="details"
            @queue-track="enqueue"
          />
        </q-card-section>
      </template>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { useDialogPluginComponent, useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { useAudioPlayerStore } from './audioPlayer'
import { playTracks } from './musicPlayback'
import { fetchMix } from './listening'
import { formatTrackDuration } from './musicTracks'
import MusicTrackList from './MusicTrackList.vue'

const props = defineProps({ mode: { type: String, required: true }, seed: String })
defineEmits([...useDialogPluginComponent.emits])
const { dialogRef, onDialogHide, onDialogOK, onDialogCancel } = useDialogPluginComponent()
const { t } = useI18n()
const $q = useQuasar()
const router = useRouter()
const player = useAudioPlayerStore()
const remote = useRemoteControlStore()
const mix = ref(null)
const loading = ref(true)
const starting = ref(false)
const failed = ref(false)
const controller = new AbortController()
const canQueue = computed(
  () => !!player.currentTrack && !player.currentTrack.bookGuid && !remote.hasRemoteTarget,
)

async function load() {
  failed.value = false
  loading.value = true
  try {
    mix.value = await fetchMix(props.mode, { seed: props.seed, signal: controller.signal })
  } catch (error) {
    failed.value = error.response?.status !== 404
  } finally {
    loading.value = false
  }
}

async function start(index) {
  if (starting.value || index < 0) return
  starting.value = true
  try {
    await playTracks(
      mix.value.tracks,
      index,
      0,
      (device) => {
        $q.notify({ message: t('audioPlayer.sentToDevice', { device }) })
      },
      mix.value.options,
    )
    if (!controller.signal.aborted) onDialogOK()
  } catch {
    $q.notify({ type: 'negative', message: t('audioPlayer.unavailable') })
  } finally {
    starting.value = false
  }
}

function enqueue(next, track) {
  const item = mix.value.tracks.find((row) => row.guid === track.guid)
  if (!item || !canQueue.value) return
  player.addToQueue(item, next)
  $q.notify({
    message: t(next ? 'audioPlayer.queuedNext' : 'audioPlayer.queuedLast', { count: 1 }),
  })
}

function details(track) {
  onDialogOK()
  void router.push('/media/' + track.guid)
}

onMounted(load)
onBeforeUnmount(() => controller.abort())
</script>

<style scoped>
.mix-dialog {
  width: min(620px, 100%);
  display: flex;
  flex-direction: column;
  max-height: min(84dvh, 780px);
}
.mix-scroll {
  overflow-y: auto;
  overscroll-behavior: contain;
  min-height: 0;
}
</style>
