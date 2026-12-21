<template>
  <div v-if="player.isVisible" class="audio-player">
    <div v-if="notice" class="audio-notice" role="status">
      <span class="ellipsis">{{ notice }} · {{ track?.title }}</span>
      <q-btn v-if="player.error && player.requestedTrack" flat dense no-caps
        :label="$t('audioPlayer.retry')" @click="player.retry()" />
      <q-btn flat round dense icon="mdi-close" :aria-label="$t('audioPlayer.close')" @click="player.close()" />
    </div>

    <section class="mini" :aria-label="$t('audioPlayer.nowPlaying')">
      <button type="button" class="audio-identity" :aria-label="$t('audioPlayer.open') + ' · ' + track?.title"
        :disabled="!track" @click="expanded = true">
        <span class="mini-cover">
          <img v-if="artwork" :src="artwork" alt="" />
          <q-icon v-else :name="placeholder" size="24px" />
        </span>
        <span class="identity-text">
          <strong class="ellipsis">{{ track?.title || $t('audioPlayer.noTrack') }}</strong>
          <span v-if="byline" class="ellipsis">{{ byline }}</span>
        </span>
      </button>

      <AudioTransport compact />

      <div class="mini-utilities">
        <span class="mini-time">{{ player.formattedCurrentTime }} / {{ player.formattedDuration }}</span>
        <AudioHandoff v-if="song" class="mini-handoff" />
        <q-btn v-if="song" round dense flat :icon="saveIcon" :aria-label="saveLabel" :loading="toggling"
          :class="{ saved: isFavorited }" @click="toggle()" />
        <q-btn v-if="song" flat round dense class="large-only" icon="mdi-microphone-variant"
          :aria-label="$t('mediaDetail.lyrics')" @click="panel='lyrics'" />
        <q-btn flat round dense class="large-only" icon="mdi-playlist-music" :aria-label="$t('audioPlayer.queue')"
          @click="panel='queue'" />
        <div class="sound">
          <q-btn flat round dense :icon="volumeIcon"
            :aria-label="$t(player.volume ? 'audioPlayer.mute' : 'audioPlayer.unmute')" @click="toggleMute" />
          <q-slider color="white" dense :model-value="player.volume" :min="0" :max="1" :step="0.01"
            :aria-label="$t('audioPlayer.volume')" @update:model-value="player.setVolume($event,false)"
            @change="player.setVolume($event)" />
        </div>
        <q-btn flat round dense class="large-only" icon="mdi-close" :aria-label="$t('audioPlayer.close')"
          @click="player.close()" />
      </div>
      <AudioTimeline compact />
    </section>

    <q-dialog v-model="expanded" maximized transition-show="slide-up" transition-hide="slide-down">
      <div class="now-playing" role="region" :aria-label="$t('audioPlayer.nowPlaying')">
        <img v-if="artwork" class="wash" :src="artwork" alt="" />
        <header class="playing-header">
          <q-btn v-close-popup flat round icon="mdi-chevron-down" size="lg" :aria-label="$t('audioPlayer.collapse')" />
          <div class="text-center ellipsis">
            <span>{{ $t('audioPlayer.' + contextKey) }}</span>
            <strong v-if="contextTitle" class="ellipsis">{{ contextTitle }}</strong>
          </div>
          <q-btn flat round icon="mdi-dots-vertical" :aria-label="$t('audioPlayer.options')">
            <q-menu>
              <q-list dark>
                <q-item v-for="action in actions" :key="action.label" clickable v-close-popup @click="action.run">
                  <q-item-section avatar><q-icon :name="action.icon" /></q-item-section>
                  <q-item-section>{{ $t(action.label) }}</q-item-section>
                </q-item>
              </q-list>
            </q-menu>
          </q-btn>
        </header>
        <div class="now-body">
          <div class="sleeve">
            <img v-if="artwork" :key="artwork" :src="artwork" :alt="track?.albumTitle || track?.title" />
            <q-icon v-else :name="placeholder" size="100px" />
          </div>
          <div class="deck">
            <div class="track-heading">
              <div>
                <h1 class="ellipsis-2-lines">{{ track?.title }}</h1>
                <button v-if="track?.artistGuid" type="button" class="artist ellipsis" @click="details(track.artistGuid)">
                  {{ byline }}
                </button>
                <span v-else-if="byline" class="artist ellipsis">{{ byline }}</span>
              </div>
              <q-btn v-if="song" flat round :icon="saveIcon" :aria-label="saveLabel" :loading="toggling"
                size="lg" :class="{ saved:isFavorited }" @click="toggle()" />
            </div>
            <div v-if="notice" class="ellipsis text-caption text-grey-4" role="status">
              {{ notice }} · {{ track?.title }}
            </div>
            <AudioTimeline />
            <AudioTransport />
            <div class="secondary">
              <template v-if="song">
                <AudioHandoff />
                <q-btn flat round icon="mdi-microphone-variant" :aria-label="$t('mediaDetail.lyrics')" @click="panel='lyrics'" />
                <q-btn flat round icon="mdi-playlist-plus" :aria-label="$t('common.addToList')" @click="addToList" />
              </template>
              <template v-else-if="track?.bookGuid">
                <q-btn flat round icon="mdi-rewind-15" :aria-label="$t('audioPlayer.chapterBack')"
                  @click="player.seek(player.currentTime - 15)" />
                <q-btn flat round icon="mdi-fast-forward-15" :aria-label="$t('audioPlayer.chapterForward')"
                  @click="player.seek(player.currentTime + 15)" />
              </template>
              <q-btn flat round icon="mdi-playlist-music" :aria-label="$t('audioPlayer.queue')" @click="panel='queue'" />
            </div>
          </div>
        </div>
      </div>
    </q-dialog>
    <AudioPanels v-if="panel" :panel="panel" @close="panel=''" />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { useAudioPlayerStore } from 'src/stores/audioPlayer'
import { downloadLabelKey } from 'src/utils/downloadPhase'
import { useFavorite } from 'src/composables/useFavorite'
import { usePosterSource } from 'src/composables/usePosterSource'
import { useAudioSession } from 'src/composables/useMediaSession'
import AddToListDialog from 'src/components/AddToListDialog.vue'
import AudioHandoff from './audio/AudioHandoff.vue'
import AudioPanels from './audio/AudioPanels.vue'
import AudioTimeline from './audio/AudioTimeline.vue'
import AudioTransport from './audio/AudioTransport.vue'

const router = useRouter()
const $q = useQuasar()
const { t } = useI18n()
const player = useAudioPlayerStore()
const expanded = ref(false)
const panel = ref('')
const track = computed(() => player.currentTrack || player.requestedTrack)
const song = computed(() => !player.currentTrack?.bookGuid && player.currentTrack?.guid)
const artwork = usePosterSource(() => track.value?.albumArt)
const byline = computed(() => track.value?.artist || track.value?.albumTitle)
const placeholder = computed(() => track.value?.bookGuid ? 'mdi-book-music-outline' : 'mdi-album')
const contextTitle = computed(() => track.value?.playlistTitle || track.value?.albumTitle)
const contextKey = computed(() => {
  if (track.value?.playlistTitle) return 'fromPlaylist'
  return track.value?.albumTitle && !track.value?.bookGuid ? 'fromAlbum' : 'nowPlaying'
})
const notice = computed(() => {
  if (player.error === 'request') return t('audioPlayer.request')
  if (player.error === 'paused') return t(downloadLabelKey('paused'))
  if (player.error) return t('audioPlayer.unavailable')
  const phase = player.statusMessage
  if (!phase) return ''
  if (['reconnecting', 'searching', 'preparing'].includes(phase)) return t('audioPlayer.' + phase)
  const label = t(downloadLabelKey(phase))
  const progress = player.downloadProgress
  return progress > 0 && ['downloading', 'transferring', 'in_progress'].includes(phase)
    ? Math.round(progress) + '% · ' + label
    : label
})
const { isFavorited, toggling, checkStatus, toggle } = useFavorite(() => ({ typePrefix: 'music', guid: song.value }))
const saveLabel = computed(() => t(isFavorited.value ? 'common.removeFromFavorites' : 'common.addToFavorites'))
const saveIcon = computed(() => isFavorited.value ? 'mdi-check-circle' : 'mdi-plus-circle-outline')
const previousVolume = ref(0.8)
const volumeIcon = computed(() => player.volume === 0 ? 'mdi-volume-off' : player.volume < 0.5 ? 'mdi-volume-medium' : 'mdi-volume-high')

watch(song, guid => {
  isFavorited.value = false
  if (guid) void checkStatus()
}, { immediate:true })
watch(() => player.isVisible, visible => {
  if (!visible) { expanded.value = false; panel.value = '' }
})

useAudioSession(player, artwork)

function toggleMute() {
  if (player.volume) {
    previousVolume.value = player.volume
    player.setVolume(0)
  } else player.setVolume(previousVolume.value)
}
function details(guid) {
  expanded.value = false
  router.push('/media/' + guid)
}
function addToList() {
  if (!song.value) return
  $q.dialog({ component: AddToListDialog, componentProps: {
    mediaGuid: song.value, mediaTitle: player.currentTrack.title, mediaType: 'SONGS',
  }})
}
const actions = computed(() => {
  const item = track.value
  const items = []
  if (item?.guid) items.push({ icon:'mdi-information-outline', label:'common.posterDetails', run: () => details(item.bookGuid || item.guid) })
  if (item?.artistGuid) items.push({ icon:'mdi-account-music-outline', label:'audioPlayer.artist', run: () => details(item.artistGuid) })
  if (item?.albumGuid) items.push({ icon:'mdi-album', label:'audioPlayer.album', run: () => details(item.albumGuid) })
  if (song.value) items.push({ icon:'mdi-playlist-plus', label:'common.addToList', run:addToList })
  items.push({ icon:'mdi-stop', label:'audioPlayer.close', run: () => player.close() })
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
  display:flex;
  align-items:center;
  gap: 8px;
  padding: 5px 16px 10px;
  font-size: 13px;
  .ellipsis { flex: 1; }
}
.mini {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0,1fr);
  align-items: center;
  min-height: 78px;
  padding: 8px 18px;
  gap: 12px;
}
.mini-cover, .sleeve {
  aspect-ratio: 1;
  background: linear-gradient(135deg,#223145,#111723);
  display: grid;
  place-items: center;
  color: #aab9cd;
  overflow: hidden;
  img { display: block; width: 100%; height: 100%; object-fit: cover; }
}
.mini-cover {
  flex: 0 0 52px;
  border-radius: 6px;
}
.audio-identity, .artist {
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
button { cursor: pointer; }
button:focus-visible { outline: 2px solid #78d5ff; outline-offset: 3px; }
.identity-text {
  min-width: 0;
  display: grid;
  gap: 2px;
  font-size: 15px;
  span { font-size:13px; color:#b6c0cd; }
}
.mini-utilities, .sound {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}
.mini-time {
  margin-right:12px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: #c4cfdf;
  white-space: nowrap;
}
.sound { margin: 0 6px; .q-slider { width: clamp(72px,6vw,128px); } }
.saved { color: #65d5ff; }

.now-playing {
  color: #fff;
  background: #0c111a;
  position: relative;
  isolation: isolate;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: max(10px,env(safe-area-inset-top,0px)) max(22px,env(safe-area-inset-right,0px))
    max(20px,env(safe-area-inset-bottom,0px)) max(22px,env(safe-area-inset-left,0px));
  display:flex;
  flex-direction:column;
  &::before {
    content:'';
    position:absolute;
    inset:0;
    z-index:-1;
    background:linear-gradient(to bottom, #142b4944 0%, #0c111ad0 68%, #090d14 100%);
    pointer-events:none;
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
  opacity: .67;
  pointer-events: none;
}
.playing-header {
  align-self:center;
  display:grid;
  grid-template-columns: 52px minmax(0, 1fr) 52px;
  align-items:center;
  justify-items:center;
  gap: 5px;
  width: min(1120px,100% + 24px);
  .text-center { max-width:100%; line-height:1.35; font-size:12px; color:#e8ebf2; }
  strong { display:block; font-size:14px; color:white; }
}
.now-body {
  flex:1;
  margin:auto;
  padding-top:clamp(10px,2.4dvh,38px);
  width: min(100%, 495px);
  display:flex;
  flex-direction:column;
  align-items:center;
  justify-content:space-evenly;
  gap: clamp(24px, 5dvh,72px);
}
.sleeve {
  flex:none;
  width:min(100%, max(154px, calc(100dvh - 411px)));
  border-radius:12px;
  box-shadow:0 20px 58px rgba(0,0,0,.33);
}
.deck {
  width: 100%;
  display:grid;
  min-width:0;
  gap:clamp(10px,2.6dvh,32px);
}
.track-heading {
  display:grid;
  grid-template-columns:minmax(0,1fr) auto;
  align-items:center;
  gap:8px;
  h1 {
    font-size:clamp(23px,3.55vw,34px);
    line-height:1.18;
    letter-spacing:-.03em;
    font-weight:750;
    margin:0;
    overflow-wrap:anywhere;
  }
  .q-btn { margin-right:-9px; }
}
.artist {
  display:block;
  max-width:100%;
  margin-top:5px;
  font-size:clamp(15px,2.6vw,18px);
  line-height:1.3;
  color: #c4cbd7;
}
button.artist:hover { text-decoration: underline; }
.secondary { display:flex; align-items:center; justify-content:space-between; color: #dee6f2; }
@media (min-width: 900px), (min-width: 580px) and (orientation: landscape) {
  .now-body {
    max-width:1100px;
    width:100%;
    flex-direction:row;
    justify-content:center;
    padding-bottom:min(70px,6vh);
    gap:clamp(28px,6vw,116px);
  }
  .sleeve { width:min(48%, 70dvh); }
  .deck { max-width:480px; width:47%; }
}
@media (max-height: 480px) and (orientation: landscape) {
  .now-playing { padding-top:env(safe-area-inset-top,0px); padding-bottom:env(safe-area-inset-bottom,0px); }
  .now-body { padding-block:6px; }
  .deck { gap:6px; }
  .sleeve { width:min(42%, 65dvh); }
  .track-heading h1 { font-size:20px; }
}
@media (max-width: 1250px) { .mini-time { display:none; } }
@media (max-width: 1023px) { .sound { display:none; } }
@media (max-width: 760px) { .mini-utilities { gap:0; } }
@media (max-width: 699px) {
  .audio-player {
    border-radius: 12px;
    background: #1b2534;
    margin: 3px 8px;
    box-shadow: 0 6px 20px #0003;
  }
  .mini {
    grid-template-columns: minmax(0, 1fr) auto auto;
    min-height:62px;
    padding:7px 5px 9px 8px;
    gap:2px;
  }
  .large-only { display:none; }
  .mini-utilities { grid-area:1 / 2; gap:3px; }
  .mini-cover { flex-basis:44px; }
  .audio-identity { gap:10px; }
  .identity-text { font-size:14px; span { font-size:12px; } }
}
@media (max-width: 359px) { .mini-handoff { display:none; } }
</style>
