<template>
  <div v-if="player.isVisible" class="audio-player">
    <div v-if="notice" class="audio-notice" role="status">
      <span class="ellipsis">{{ notice }} · {{ title }}</span>
      <q-btn
        v-if="player.error && player.requestedTrack"
        flat
        dense
        no-caps
        :label="$t('audioPlayer.retry')"
        @click="player.retry()"
      />
      <q-btn
        flat
        round
        dense
        :icon="closeIcon"
        :aria-label="$t(closeLabel)"
        @click="player.close()"
      />
    </div>

    <section
      class="mini"
      :aria-label="$t('audioPlayer.nowPlaying')"
      :key="deviceKey"
      v-track-swipe.horizontal.prevent="swipe"
      @click.capture="afterSwipe"
    >
      <div class="audio-identity">
        <button
          type="button"
          class="mini-cover"
          :aria-label="$t('audioPlayer.open') + ' · ' + title"
          :disabled="!track && !player.remote"
          @click="expanded = true"
        >
          <img v-if="artwork" :src="artwork" alt="" draggable="false" />
          <q-icon v-else :name="placeholder" size="24px" />
        </button>
        <TrackIdentity
          compact
          :track="track"
          :title="title"
          :device="deviceName"
          @details="details"
        />
      </div>

      <AudioTransport :player="player" compact />

      <div class="mini-utilities">
        <span v-if="player.duration" class="mini-time"
          >{{ player.formattedCurrentTime }} / {{ player.formattedDuration }}</span
        >
        <AudioHandoff v-if="song && !player.remote" class="mini-handoff" />
        <q-btn
          v-if="song"
          round
          dense
          flat
          :icon="saveIcon"
          :aria-label="saveLabel"
          :loading="toggling"
          :aria-pressed="isFavorited"
          :color="isFavorited ? 'red' : undefined"
          @click="toggle()"
        />
        <q-btn
          v-if="song && !player.remote"
          flat
          round
          dense
          class="large-only"
          icon="mdi-microphone-variant"
          :aria-label="$t('mediaDetail.lyrics')"
          @click="panel = 'lyrics'"
        />
        <q-btn
          v-if="!player.remote"
          flat
          round
          dense
          class="large-only"
          icon="mdi-playlist-music"
          :aria-label="$t('audioPlayer.queue')"
          @click="panel = 'queue'"
        />
        <PlayerVolume v-if="volumeControl" class="sound" :player="player" />
        <q-btn
          flat
          round
          dense
          class="large-only"
          :icon="closeIcon"
          :aria-label="$t(closeLabel)"
          @click="player.close()"
        />
      </div>
      <AudioTimeline v-if="!player.remote || player.duration" compact :player="player" />
    </section>

    <q-dialog v-model="expanded" maximized transition-show="slide-up" transition-hide="slide-down">
      <div class="now-playing" role="region" :aria-label="$t('audioPlayer.nowPlaying')">
        <img v-if="artwork" class="wash" :src="artwork" alt="" />
        <header class="playing-header">
          <q-btn
            v-close-popup
            flat
            round
            icon="mdi-chevron-down"
            size="lg"
            :aria-label="$t('audioPlayer.collapse')"
          />
          <div class="text-center ellipsis">
            <span>{{ $t('audioPlayer.' + contextKey) }}</span>
            <button
              v-if="contextKey === 'fromAlbum' && track?.albumGuid"
              class="ellipsis album-link"
              type="button"
              @click="details(track.albumGuid)"
            >
              {{ contextTitle }}
            </button>
            <strong v-else-if="contextTitle" class="ellipsis">{{ contextTitle }}</strong>
          </div>
          <q-btn flat round icon="mdi-dots-vertical" :aria-label="$t('audioPlayer.options')">
            <q-menu>
              <q-list dark>
                <q-item
                  v-for="action in actions"
                  :key="action.label"
                  clickable
                  v-close-popup
                  @click="action.run"
                >
                  <q-item-section avatar><q-icon :name="action.icon" /></q-item-section>
                  <q-item-section>{{ $t(action.label) }}</q-item-section>
                </q-item>
              </q-list>
            </q-menu>
          </q-btn>
        </header>
        <div class="now-body">
          <div
            class="sleeve"
            :class="{ 'video-art': track?.video }"
            v-track-swipe.horizontal.prevent="swipe"
          >
            <img
              v-if="artwork"
              :key="artwork"
              :src="artwork"
              :alt="track?.albumTitle || title"
              draggable="false"
            />
            <q-icon v-else :name="placeholder" size="100px" />
          </div>
          <div class="deck">
            <div class="track-heading">
              <TrackIdentity :track="track" :title="title" @details="details" />
              <q-btn
                v-if="song"
                flat
                round
                :icon="saveIcon"
                :aria-label="saveLabel"
                :loading="toggling"
                size="lg"
                :aria-pressed="isFavorited"
                :color="isFavorited ? 'red' : undefined"
                @click="toggle()"
              />
            </div>
            <div v-if="notice" class="ellipsis text-caption text-grey-4" role="status">
              {{ notice }} · {{ track?.title }}
            </div>
            <AudioTimeline v-if="!player.remote || player.duration" :player="player" />
            <AudioTransport :player="player" />
            <div v-if="player.remote" class="secondary remote">
              <PlayerVolume v-if="volumeControl" :player="player" class="col" />
              <q-btn
                v-if="player.canReceive"
                flat
                round
                icon="mdi-play-circle-outline"
                :aria-label="$t('playPage.nativePlayback.receive')"
                @click="receive"
              />
              <q-btn
                v-if="player.canStop"
                flat
                round
                icon="mdi-stop"
                :aria-label="$t('remoteControl.stopCommand')"
                @click="player.stop()"
              />
              <q-btn
                flat
                round
                :icon="closeIcon"
                :aria-label="$t(closeLabel)"
                @click="player.close()"
              />
            </div>
            <div v-else class="secondary">
              <template v-if="song">
                <AudioHandoff />
                <q-btn
                  flat
                  round
                  icon="mdi-microphone-variant"
                  :aria-label="$t('mediaDetail.lyrics')"
                  @click="panel = 'lyrics'"
                />
                <q-btn
                  flat
                  round
                  icon="mdi-playlist-plus"
                  :aria-label="$t('common.addToList')"
                  @click="addToList"
                />
              </template>
              <template v-else-if="track?.bookGuid">
                <q-btn
                  flat
                  round
                  icon="mdi-rewind-15"
                  :aria-label="$t('audioPlayer.chapterBack')"
                  @click="player.seek(player.currentTime - 15)"
                />
                <q-btn
                  flat
                  round
                  icon="mdi-fast-forward-15"
                  :aria-label="$t('audioPlayer.chapterForward')"
                  @click="player.seek(player.currentTime + 15)"
                />
              </template>
              <q-btn
                flat
                round
                icon="mdi-playlist-music"
                :aria-label="$t('audioPlayer.queue')"
                @click="panel = 'queue'"
              />
            </div>
          </div>
        </div>
      </div>
    </q-dialog>
    <AudioPanels v-if="panel && !player.remote" :panel="panel" @close="panel = ''" />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useQuasar, TouchPan as vTrackSwipe } from 'quasar'
import { useNowPlaying } from 'src/features/music/useNowPlaying'
import { musicDeviceName } from 'src/features/music/musicPlayback'
import { receivePlayback } from 'src/features/remote-control/mediaHandoff'
import TrackIdentity from 'src/features/music/controls/TrackIdentity.vue'
import PlayerVolume from 'src/features/music/controls/PlayerVolume.vue'
import RemoteMessageDialog from 'src/features/music/controls/RemoteMessageDialog.vue'
import { downloadLabelKey } from 'src/features/downloads/downloadPhase'
import { useFavorite } from 'src/features/library/useFavorite'
import { usePosterSource } from 'src/features/library/artwork/usePosterSource'
import { useAudioSession } from 'src/features/playback/useMediaSession'
import AddToListDialog from 'src/features/library/lists/AddToListDialog.vue'
import AudioHandoff from 'src/features/music/controls/AudioHandoff.vue'
import AudioPanels from 'src/features/music/controls/AudioPanels.vue'
import AudioTimeline from 'src/features/music/controls/AudioTimeline.vue'
import AudioTransport from 'src/features/music/controls/AudioTransport.vue'

const router = useRouter()
const $q = useQuasar()
const { t } = useI18n()
const {
  local,
  remote,
  key: deviceKey,
  player,
  track,
  song,
  stateLabel,
  failed,
  refresh,
} = useNowPlaying()
const expanded = ref(false)
const panel = ref('')
const deviceName = computed(() => (deviceKey.value ? musicDeviceName(remote.targetDevice) : ''))
const title = computed(
  () => track.value?.title || t(deviceKey.value ? stateLabel.value : 'audioPlayer.noTrack'),
)
const localArtwork = usePosterSource(() => (local.currentTrack || local.requestedTrack)?.albumArt)
const extraArtwork = usePosterSource(() =>
  deviceKey.value || !local.currentTrack?.albumArt ? track.value?.albumArt : null,
)
const artwork = computed(() =>
  deviceKey.value ? extraArtwork.value : localArtwork.value || extraArtwork.value,
)
const volumeControl = computed(
  () => !player.value.remote || player.value.canChangeVolume || player.value.canMute,
)
const closeIcon = computed(() => (deviceKey.value ? 'mdi-cast-off' : 'mdi-close'))
const closeLabel = computed(() =>
  deviceKey.value ? 'remoteControl.disconnect' : 'audioPlayer.close',
)
const placeholder = computed(() =>
  track.value?.video
    ? 'mdi-movie-open-outline'
    : track.value?.bookGuid
      ? 'mdi-book-music-outline'
      : deviceKey.value && !track.value
        ? 'mdi-cast'
        : 'mdi-album',
)
const contextTitle = computed(
  () => deviceName.value || track.value?.playlistTitle || track.value?.albumTitle,
)
const contextKey = computed(() => {
  if (deviceKey.value) return 'playingOn'
  if (track.value?.playlistTitle) return 'fromPlaylist'
  return track.value?.albumTitle && !track.value?.bookGuid ? 'fromAlbum' : 'nowPlaying'
})
const notice = computed(() => {
  if (deviceKey.value) return failed.value ? t('remoteControl.commandFailed') : ''
  if (local.error === 'request') return t('audioPlayer.request')
  if (local.error === 'paused') return t(downloadLabelKey('paused'))
  if (local.error) return t('audioPlayer.unavailable')
  const phase = local.statusMessage
  if (!phase) return ''
  if (['reconnecting', 'searching', 'preparing'].includes(phase)) return t('audioPlayer.' + phase)
  const label = t(downloadLabelKey(phase))
  const progress = local.downloadProgress
  return progress > 0 && ['downloading', 'transferring', 'in_progress'].includes(phase)
    ? Math.round(progress) + '% · ' + label
    : label
})
const { isFavorited, toggling, checkStatus, toggle } = useFavorite(() => ({
  typePrefix: 'music',
  guid: song.value,
}))
const saveLabel = computed(() =>
  t(isFavorited.value ? 'common.removeFromFavorites' : 'common.addToFavorites'),
)
const saveIcon = computed(() => (isFavorited.value ? 'mdi-heart' : 'mdi-heart-outline'))
watch(
  song,
  (guid) => {
    isFavorited.value = false
    if (guid) void checkStatus()
  },
  { immediate: true },
)
watch([() => player.value.isVisible, deviceKey], ([visible, target], [, previous]) => {
  if (!visible || target !== previous) {
    expanded.value = false
    panel.value = ''
  }
})

useAudioSession(local, localArtwork)

let ignoreClickUntil = 0
function swipe({ evt, isFinal, offset, distance }) {
  if (
    !isFinal ||
    evt.type === 'touchcancel' ||
    evt.target?.closest?.('.q-slider, .volume, .timeline')
  )
    return
  if (distance.x < 45 || distance.x < distance.y * 1.4) return
  ignoreClickUntil = performance.now() + 350
  const p = player.value
  if (!track.value || p.isLoading) return
  if (offset.x < 0 && p.hasNext) p.next()
  else if (offset.x > 0 && (p.hasPreviousTrack ?? p.hasPrevious)) p.previous({ skip: true })
}
function afterSwipe(event) {
  if (event.detail === 0 || performance.now() >= ignoreClickUntil) return
  event.preventDefault()
  event.stopPropagation()
}

async function receive() {
  const target = deviceKey.value
  const ok = await receivePlayback(remote.targetDevice, router).catch(() => false)
  if (target !== deviceKey.value) return
  if (ok) remote.clearTargetDevice()
  else failed.value = true
}

function details(guid) {
  expanded.value = false
  router.push('/media/' + guid)
}
function addToList() {
  if (!song.value) return
  $q.dialog({
    component: AddToListDialog,
    componentProps: {
      mediaGuid: song.value,
      mediaTitle: track.value.title,
      mediaType: 'SONGS',
    },
  })
}
const actions = computed(() => {
  const item = track.value
  const items = []
  if (item?.guid)
    items.push({
      icon: 'mdi-information-outline',
      label: 'common.posterDetails',
      run: () => details(item.bookGuid || item.guid),
    })
  if (item?.artistGuid)
    items.push({
      icon: 'mdi-account-music-outline',
      label: 'audioPlayer.artist',
      run: () => details(item.artistGuid),
    })
  if (item?.albumGuid)
    items.push({
      icon: 'mdi-album',
      label: 'audioPlayer.album',
      run: () => details(item.albumGuid),
    })
  if (song.value)
    items.push({ icon: 'mdi-playlist-plus', label: 'common.addToList', run: addToList })
  if (deviceKey.value) {
    if (remote.supportsDisplayMessage)
      items.push({
        icon: 'mdi-message-outline',
        label: 'remoteControl.sendMessage',
        run: () => $q.dialog({ component: RemoteMessageDialog }),
      })
    items.push({ icon: 'mdi-refresh', label: 'common.refresh', run: refresh })
  }
  items.push({
    icon: deviceKey.value ? closeIcon.value : 'mdi-stop',
    label: closeLabel.value,
    run: () => player.value.close(),
  })
  return items
})
</script>

<style lang="scss" scoped>
.audio-player {
  background: #101621;
  color: #fff;
  position: relative;
}
.audio-notice {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 16px 10px;
  font-size: 13px;
  .ellipsis {
    flex: 1;
  }
}
.mini {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  min-height: 78px;
  padding: 8px 18px;
  gap: 12px;
}
.mini,
.sleeve {
  touch-action: pan-y;
  user-select: none;
}
.mini-cover,
.sleeve {
  aspect-ratio: 1;
  background: linear-gradient(135deg, #223145, #111723);
  display: grid;
  place-items: center;
  color: #aab9cd;
  overflow: hidden;
  img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
}
.mini-cover {
  padding: 0;
  border: none;
  flex: 0 0 52px;
  border-radius: 6px;
}
.audio-identity {
  display: flex;
  padding: 0;
  align-items: center;
  gap: 12px;
  min-width: 0;
  text-align: left;
  border: none;
  background: none;
  color: inherit;
  font: inherit;
}
button {
  cursor: pointer;
}
button:focus-visible {
  outline: 2px solid #78d5ff;
  outline-offset: 3px;
}
.mini-utilities {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}
.mini-time {
  margin-right: 12px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: #c4cfdf;
  white-space: nowrap;
}
.sound {
  margin: 0 6px;
  width: clamp(122px, 10vw, 190px);
}

.now-playing {
  color: #fff;
  background: #0c111a;
  position: relative;
  isolation: isolate;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: max(10px, env(safe-area-inset-top, 0px)) max(22px, env(safe-area-inset-right, 0px))
    max(20px, env(safe-area-inset-bottom, 0px)) max(22px, env(safe-area-inset-left, 0px));
  display: flex;
  flex-direction: column;
  &::before {
    content: '';
    position: absolute;
    inset: 0;
    z-index: -1;
    background: linear-gradient(to bottom, #142b4944 0%, #0c111ad0 68%, #090d14 100%);
    pointer-events: none;
  }
}
.wash {
  position: absolute;
  z-index: -2;
  inset: 0;
  width: 100%;
  height: 84%;
  object-fit: cover;
  filter: blur(85px) saturate(130%);
  opacity: 0.67;
  pointer-events: none;
}
.playing-header {
  align-self: center;
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr) 52px;
  align-items: center;
  justify-items: center;
  gap: 5px;
  width: min(1120px, 100% + 24px);
  .text-center {
    max-width: 100%;
    line-height: 1.35;
    font-size: 12px;
    color: #e8ebf2;
  }
  .album-link {
    background: none;
    border: 0;
    padding: 2px 6px;
    cursor: pointer;
    font-weight: bold;
    font-family: inherit;
    &:hover,
    &:focus-visible {
      text-decoration: underline;
    }
  }
  strong,
  .album-link {
    display: block;
    margin-inline: auto;
    max-width: 100%;
    font-size: 14px;
    color: white;
  }
}
.now-body {
  flex: 1;
  margin: auto;
  padding-top: clamp(10px, 2.4dvh, 38px);
  width: min(100%, 495px);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: space-evenly;
  gap: clamp(24px, 5dvh, 72px);
}
.sleeve {
  flex: none;
  width: min(100%, max(154px, calc(100dvh - 411px)));
  border-radius: 12px;
  box-shadow: 0 20px 58px rgba(0, 0, 0, 0.33);
}
.deck {
  width: 100%;
  display: grid;
  min-width: 0;
  gap: clamp(10px, 2.6dvh, 32px);
}
.track-heading {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  .q-btn {
    margin-right: -9px;
  }
}
.secondary.remote {
  gap: 8px;
  justify-content: flex-end;
}
.sleeve.video-art img {
  object-fit: contain;
}
.secondary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: #dee6f2;
}
@media (min-width: 900px), (min-width: 580px) and (orientation: landscape) {
  .now-body {
    max-width: 1100px;
    width: 100%;
    flex-direction: row;
    justify-content: center;
    padding-bottom: min(70px, 6vh);
    gap: clamp(28px, 6vw, 116px);
  }
  .sleeve {
    width: min(48%, 70dvh);
  }
  .deck {
    max-width: 480px;
    width: 47%;
  }
}
@media (max-height: 480px) and (orientation: landscape) {
  .now-playing {
    padding-top: env(safe-area-inset-top, 0px);
    padding-bottom: env(safe-area-inset-bottom, 0px);
  }
  .now-body {
    padding-block: 6px;
  }
  .deck {
    gap: 6px;
  }
  .sleeve {
    width: min(42%, 65dvh);
  }
}
@media (max-width: 1250px) {
  .mini-time {
    display: none;
  }
}
@media (max-width: 1023px) {
  .sound {
    display: none;
  }
}
@media (max-width: 760px) {
  .mini-utilities {
    gap: 0;
  }
}
@media (max-width: 699px) {
  .audio-player {
    border-radius: 12px;
    background: #1b2534;
    margin: 3px 8px;
    box-shadow: 0 6px 20px #0003;
  }
  .mini {
    grid-template-columns: minmax(0, 1fr) auto auto;
    min-height: 62px;
    padding: 7px 5px 9px 8px;
    gap: 2px;
  }
  .large-only {
    display: none;
  }
  .mini-utilities {
    grid-area: 1 / 2;
    gap: 3px;
  }
  .mini-cover {
    flex-basis: 44px;
  }
  .audio-identity {
    gap: 10px;
  }
}
@media (max-width: 359px) {
  .mini-handoff {
    display: none;
  }
}
</style>
