<template>
  <div class="timeline" :class="{ compact }">
    <q-slider
      :key="player.currentTrack?.guid"
      color="white"
      track-color="grey-7"
      :aria-label="$t('audioPlayer.seek')"
      :model-value="drag ?? player.currentTime"
      :max="player.duration || 1"
      :step="0.1"
      :disable="
        !player.duration || player.canSeek === false || (!player.currentTrack && !player.remote)
      "
      :track-size="compact ? '3px' : '4px'"
      :thumb-size="compact ? '10px' : '13px'"
      :label="compact"
      :label-value="formatTime(drag ?? player.currentTime)"
      label-text-color="dark"
      @update:model-value="drag = $event"
      @change="commit"
      @pan="onPan"
    />
    <div v-if="!compact" class="times">
      <span>{{ formatTime(drag ?? player.currentTime) }}</span>
      <span>{{ player.formattedDuration }}</span>
    </div>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { formatTime } from 'src/shared/composables/useMediaFormatters'

const props = defineProps({ compact: Boolean, player: { type: Object, required: true } })
const drag = ref(null)
watch(
  () => props.player.currentTrack?.guid,
  () => {
    drag.value = null
  },
)

function commit(seconds) {
  props.player.seek(seconds)
  drag.value = null
}

function onPan(phase) {
  if (phase === 'end') drag.value = null
}
</script>

<style scoped>
.timeline {
  line-height: 1;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.times {
  display: flex;
  justify-content: space-between;
  color: #ccd3df;
  margin-top: -6px;
}
.compact {
  position: absolute;
  inset: -14px 0 auto;
}
.compact :deep(.q-slider__thumb) {
  opacity: 0;
}
.compact:hover :deep(.q-slider__thumb),
.compact:focus-within :deep(.q-slider__thumb) {
  opacity: 1;
}
@media (max-width: 699px) {
  .compact {
    inset: auto 8px 0;
    height: 14px;
  }
  .compact :deep(.q-slider) {
    height: 22px;
  }
}
</style>
