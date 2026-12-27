<template>
  <div class="artwork-fallback" :style="{ '--cover-color': coverColor }" aria-hidden="true">
    <q-icon :name="icons[kind] || 'mdi-image'" size="2.25em" />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { getItemType, libraryForType } from 'src/shared/composables/useMediaFormatters'
import { libraryColor } from 'src/shared/utils/libraryColors'

const props = defineProps({ media: Object, type: String })
const icons = {
  movie: 'mdi-movie',
  show: 'mdi-television',
  game: 'mdi-gamepad-variant',
  song: 'mdi-music',
  music: 'mdi-music',
  artist: 'mdi-account-music',
  person: 'mdi-account',
  album: 'mdi-album',
  book: 'mdi-book',
}
const kind = computed(() => props.type || getItemType(props.media))
const coverColor = computed(() => {
  const item = props.media?.media_item || props.media
  const type = item?.media_type || item?.type || props.media?.item_type
  if (item?.is_audiobook || props.media?.is_audiobook || /^audiobook/i.test(type))
    return libraryColor('audiobooks')
  const library = libraryForType(type) || libraryForType(kind.value)
  return library && libraryColor(library.toLowerCase())
})
</script>

<style lang="scss" scoped>
.artwork-fallback {
  --cover-color: #8391a5;
  display: flex;
  justify-content: center;
  align-items: center;
  text-align: center;
  height: 100%;
  padding: 14px;
  background:
    linear-gradient(155deg, transparent 70%, #ffffff08 70% 74%, transparent 74% 77%, #ffffff0a 77%),
    linear-gradient(145deg, #0b0c1199, #141519 87%), var(--cover-color);
  color: white;
  font-size: clamp(1rem, 1.15vw, 1.35rem);
  .q-icon {
    color: color-mix(in srgb, var(--cover-color) 56%, white);
  }
}
</style>
