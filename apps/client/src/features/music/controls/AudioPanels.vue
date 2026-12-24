<template>
  <q-dialog :model-value="!!panel" position="bottom" @hide="emit('close')" @show="reveal">
    <q-card dark class="panel">
      <q-card-section class="row items-center no-wrap q-py-sm">
        <div class="col" style="min-width: 0">
          <div class="text-h6">{{ $t(queue ? 'audioPlayer.queue' : 'mediaDetail.lyrics') }}</div>
          <div class="text-caption text-grey-5 ellipsis">{{ player.currentTrack?.title }}</div>
        </div>
        <q-btn
          v-if="!queue"
          flat
          round
          icon="mdi-refresh"
          :aria-label="$t('common.refresh')"
          :loading="player.lyricsStatus === 'loading'"
          @click="player.loadLyrics({ refresh: true })"
        />
        <q-btn v-close-popup flat round icon="mdi-close" :aria-label="$t('common.close')" />
      </q-card-section>
      <q-separator dark />
      <template v-if="queue">
        <q-virtual-scroll
          v-if="player.playOrder.length"
          ref="list"
          class="entries"
          :items="player.playOrder"
          :virtual-scroll-item-size="60"
        >
          <template #default="{ item: idx }">
            <q-item
              :key="idx"
              clickable
              :active="idx === player.queueIndex"
              class="queue-row"
              active-class="active-track"
              @click="player.selectQueueIndex(idx)"
            >
              <q-item-section avatar>
                <q-icon
                  v-if="idx === player.queueIndex"
                  :name="player.isPlaying ? 'mdi-equalizer' : 'mdi-pause'"
                />
                <ArtworkImage
                  v-else-if="player.queue[idx]?.albumArt"
                  :src="player.queue[idx].albumArt"
                  :ratio="1"
                  class="rounded-borders"
                  width="38px"
                  alt=""
                />
                <q-icon v-else name="mdi-music-note-outline" />
              </q-item-section>
              <q-item-section>
                <q-item-label class="ellipsis text-weight-medium">{{
                  player.queue[idx]?.title
                }}</q-item-label>
                <q-item-label v-if="player.queue[idx]?.artist" caption class="ellipsis">
                  {{ player.queue[idx].artist }}
                </q-item-label>
              </q-item-section>
              <q-item-section side>
                <q-btn
                  v-if="!player.currentTrack?.bookGuid"
                  flat
                  round
                  dense
                  icon="mdi-close"
                  size="sm"
                  :aria-label="$t('audioPlayer.remove') + ' · ' + player.queue[idx]?.title"
                  @click.stop="player.removeFromQueue(idx)"
                />
              </q-item-section>
            </q-item>
          </template>
        </q-virtual-scroll>
        <q-card-section v-else>{{ $t('audioPlayer.emptyQueue') }}</q-card-section>
      </template>
      <q-card-section v-else ref="body" class="lyrics-body entries">
        <q-spinner-dots v-if="player.lyricsStatus === 'loading'" color="primary" size="32px" />
        <template v-else-if="lines.length">
          <button
            v-for="(line, index) in lines"
            :key="line.time"
            type="button"
            :aria-current="index === active"
            class="lyric"
            @click="player.seek(line.time)"
          >
            {{ line.text }}
          </button>
        </template>
        <div v-else-if="player.lyrics?.lyrics" class="plain-lyrics">{{ player.lyrics.lyrics }}</div>
        <div v-else class="text-grey-5">
          {{
            $t(
              player.lyricsStatus === 'error' ? 'audioPlayer.lyricsFailed' : 'audioPlayer.noLyrics',
            )
          }}
        </div>
      </q-card-section>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { currentLine, timedLyrics } from 'src/features/music/timedLyrics'

const props = defineProps({ panel: String })
const emit = defineEmits(['close'])
const player = useAudioPlayerStore()
const list = ref(null)
const body = ref(null)
const queue = computed(() => props.panel === 'queue')
watch(
  () => (props.panel === 'lyrics' ? player.currentTrack : null),
  (track) => {
    if (track) void player.loadLyrics()
  },
  { immediate: true },
)
const lines = computed(() =>
  props.panel === 'lyrics' && player.lyrics?.synced ? timedLyrics(player.lyrics.lyrics) : [],
)
const active = computed(() => currentLine(lines.value, player.currentTime))
function reveal() {
  if (queue.value) {
    const index = player.playOrder.indexOf(player.queueIndex)
    if (index >= 0) list.value?.scrollTo(index, 'center')
  } else {
    const target = body.value?.$el?.querySelector('[aria-current="true"]')
    target?.scrollIntoView?.({ block: 'center', behavior: 'instant' })
  }
}
watch(active, reveal, { flush: 'post' })
</script>

<style scoped>
.panel {
  width: min(100%, 620px);
  border-radius: 22px 22px 0 0 !important;
  padding-bottom: env(safe-area-inset-bottom, 0px);
  background: #101723;
}
.entries {
  max-height: 60dvh;
  overflow: auto;
  overscroll-behavior: contain;
}
.queue-row {
  min-height: 60px;
}
.active-track {
  color: #78d5ff;
  background: #209aff16;
}
.lyrics-body {
  font-size: 19px;
  line-height: 1.6;
}
.lyric,
.plain-lyrics {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.lyric {
  width: 100%;
  display: block;
  color: #a6b0bd;
  background: none;
  border: none;
  padding: 8px;
  cursor: pointer;
  font-weight: 600;
  text-align: left;
}
.lyric[aria-current='true'],
.lyric:hover {
  color: white;
}
</style>
