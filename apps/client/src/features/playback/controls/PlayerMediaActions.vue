<template>
  <div class="media-actions">
    <q-btn
      flat
      round
      data-test="player-favorite"
      :icon="media.isFavorited ? 'mdi-heart' : 'mdi-heart-outline'"
      :color="media.isFavorited ? 'red' : 'white'"
      :title="$t(favoriteLabel)"
      :aria-label="$t(favoriteLabel)"
      :aria-pressed="!!media.isFavorited"
      :loading="media.favoriteBusy"
      :disable="offline"
      @click="$emit('toggle-favorite')"
    />
    <q-btn
      flat
      round
      data-test="player-identify"
      icon="mdi-waveform"
      :title="$t('player.identifySong')"
      :aria-label="$t('player.identifySong')"
      :loading="media.identifyingLoading"
      :disable="offline || !loaded"
      @click="$emit('identify-song')"
    />
    <q-btn
      flat
      round
      data-test="player-report"
      icon="mdi-flag-outline"
      :title="$t('player.reportProblem')"
      :aria-label="$t('player.reportProblem')"
      :disable="offline"
      @click="$emit('report-problem')"
    />
    <slot />
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  media: { type: Object, required: true },
  offline: Boolean,
  loaded: Boolean,
})
defineEmits(['toggle-favorite', 'identify-song', 'report-problem'])
const favoriteLabel = computed(() =>
  props.media.isFavorited ? 'common.removeFromFavorites' : 'common.addToFavorites',
)
</script>

<style scoped>
.media-actions {
  display: flex;
  align-items: center;
}
.media-actions :deep([aria-expanded='true']) {
  color: #64b6ff;
}
</style>
