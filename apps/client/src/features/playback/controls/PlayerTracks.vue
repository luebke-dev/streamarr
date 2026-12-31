<template>
  <div class="panel" data-test="player-tracks">
    <div>
      <label for="player-audio-track">{{ $t('player.audioTrack') }}</label>
      <select
        id="player-audio-track"
        data-test="player-audio-select"
        :disabled="!tracks.audio?.length"
        :value="tracks.selectedAudio ?? ''"
        @change="$emit('select-audio', selection($event))"
      >
        <option v-if="!tracks.audio?.length" value="">{{ $t('player.noAudioTracks') }}</option>
        <option v-for="track in tracks.audio" :key="track.id" :value="track.id">
          {{ track.label
          }}<template v-if="track.external">
            · {{ $t('playPage.nativePlayback.external') }}</template
          >
        </option>
      </select>
    </div>
    <div>
      <label for="player-subtitle-track">{{ $t('player.subtitles') }}</label>
      <select
        id="player-subtitle-track"
        data-test="player-subtitle-select"
        :value="tracks.selectedSubtitle ?? ''"
        @change="$emit('select-subtitle', selection($event))"
      >
        <option value="">{{ $t('player.subtitlesOff') }}</option>
        <option v-for="track in tracks.subtitles" :key="track.id" :value="track.id">
          {{ track.label
          }}<template v-if="track.external">
            · {{ $t('playPage.nativePlayback.external') }}</template
          >
        </option>
      </select>
    </div>
  </div>
</template>

<script setup>
defineProps({ tracks: { type: Object, required: true } })
defineEmits(['select-audio', 'select-subtitle'])

// An empty value explicitly turns subtitles off. Zero is a valid browser track index.
function selection(event) {
  const { value } = event.target
  return value === '' ? null : Number(value)
}
</script>
