<template>
  <q-btn flat round dense icon="mdi-devices" :aria-label="$t('playPage.nativePlayback.transfer')">
    <q-menu v-model="open">
      <div class="q-pa-md column">
        <PlaybackHandoff
          v-if="player.currentTrack && queue"
          :guid="player.currentTrack.guid"
          :position="player.currentTime"
          :queue="queue"
          @sent="onSent"
        />
      </div>
    </q-menu>
  </q-btn>
</template>

<script setup>
import { computed, ref } from 'vue'
import PlaybackHandoff from 'src/features/remote-control/PlaybackHandoff.vue'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { remoteMusicQueue, queueOptions } from 'src/features/music/musicTracks'

const player = useAudioPlayerStore()
const open = ref(false)
const queue = computed(() =>
  remoteMusicQueue(player.queue, player.queueIndex, queueOptions(player)),
)
function onSent() {
  open.value = false
  player.pause()
}
</script>
