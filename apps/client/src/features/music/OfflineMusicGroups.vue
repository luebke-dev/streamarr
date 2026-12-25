<template>
  <q-list
    v-if="groups.length"
    class="offline-music q-mb-lg"
    :aria-label="t('audioPlayer.musicPlayback')"
  >
    <q-expansion-item
      v-for="group in groups"
      :key="group.id"
      class="music-group"
      header-class="q-px-sm"
    >
      <template #header>
        <q-item-section avatar>
          <q-img
            v-if="group.tracks[0].cover"
            class="rounded-borders"
            :src="group.tracks[0].cover"
            :ratio="1"
          />
          <q-icon v-else :name="group.kind === 'playlist' ? 'mdi-playlist-music' : 'mdi-album'" />
        </q-item-section>
        <q-item-section>
          <q-item-label class="ellipsis text-weight-medium">{{
            group.title || t('audioPlayer.songs')
          }}</q-item-label>
          <q-item-label caption>{{
            t('audioPlayer.trackCount', { count: group.tracks.length })
          }}</q-item-label>
        </q-item-section>
        <q-item-section side>
          <q-btn
            round
            flat
            icon="mdi-play"
            :aria-label="t('common.listen')"
            @click.stop="play(group, 0)"
          />
        </q-item-section>
      </template>
      <q-item
        v-for="(track, index) in group.tracks"
        :key="index"
        clickable
        :active="player.currentTrack?.guid === track.guid"
        @click="play(group, index)"
      >
        <q-item-section side>{{ index + 1 }}</q-item-section>
        <q-item-section>
          <q-item-label class="ellipsis">{{ track.title }}</q-item-label>
          <q-item-label v-if="track.artist" caption class="ellipsis">{{
            track.artist
          }}</q-item-label>
        </q-item-section>
        <q-item-section side>
          <q-btn
            flat
            round
            icon="mdi-delete-outline"
            :aria-label="t('mediaDetail.removeDownload')"
            @click.stop="$emit('remove', track)"
          />
        </q-item-section>
      </q-item>
    </q-expansion-item>
  </q-list>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { offlineScope } from '../downloads/offlineLibrary'
import { useAudioPlayerStore } from './audioPlayer'
import { localQueue, offlineMusicGroups } from './offlineMusic'

const props = defineProps({ items: { type: Array, required: true }, owner: String })
defineEmits(['remove'])
const { t } = useI18n()
const player = useAudioPlayerStore()
const groups = computed(() => offlineMusicGroups(props.items, props.owner))

function play(group, index) {
  if (!props.owner || offlineScope() !== props.owner) return
  const queue = localQueue(group)
  const position = group.tracks[index].playback
  const start = position && !position.is_completed ? position.progress_seconds || 0 : 0
  void player.play(queue[index], queue, start, index)
}
</script>
<style scoped>
.music-group {
  border-radius: 12px;
  border: 1px solid #ffffff1c;
  background: #ffffff08;
  margin-bottom: 10px;
}
</style>
