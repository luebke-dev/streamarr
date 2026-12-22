<template>
  <div class="volume">
    <q-btn
      v-if="player.canMute !== false"
      flat
      round
      dense
      :icon="icon"
      :aria-label="$t(level ? 'audioPlayer.mute' : 'audioPlayer.unmute')"
      @click="player.toggleMute()"
    />
    <q-icon v-else :name="icon" size="sm" />
    <q-slider
      v-if="player.canChangeVolume !== false"
      color="white"
      dense
      :model-value="level"
      :min="0"
      :max="1"
      :step="0.01"
      :aria-label="$t('audioPlayer.volume')"
      @update:model-value="preview"
      @change="commit"
      @pan="
        (phase) => {
          if (phase === 'end') drag = null
        }
      "
    />
  </div>
</template>
<script setup>
import { computed, ref } from 'vue'
const props = defineProps({ player: { type: Object, required: true } })
const drag = ref(null)
const level = computed(() => drag.value ?? props.player.volume)
const icon = computed(() =>
  level.value === 0
    ? 'mdi-volume-off'
    : level.value < 0.5
      ? 'mdi-volume-medium'
      : 'mdi-volume-high',
)

function preview(value) {
  if (props.player.remote) drag.value = value
  else props.player.setVolume(value, false)
}
function commit(value) {
  drag.value = null
  props.player.setVolume(value)
}
</script>
<style scoped>
.volume {
  display: flex;
  align-items: center;
  gap: 10px;
}
</style>
