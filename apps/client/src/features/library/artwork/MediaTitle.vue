<template>
  <ArtworkImage
    v-if="src && src !== failed"
    :key="src"
    :src="src"
    :alt="title"
    class="title-logo"
    fit="contain"
    position="left center"
    eager
    loading="eager"
    no-spinner
    no-transition
    @error="failed = src"
  />
  <template v-else>{{ title }}</template>
</template>

<script setup>
import { computed, ref } from 'vue'
import { getArtworkImageUrl } from 'src/shared/composables/useMediaFormatters'
import ArtworkImage from './ArtworkImage.vue'

const props = defineProps({ title: String, logoPath: String })
const src = computed(() => getArtworkImageUrl(props.logoPath))
const failed = ref(null)
</script>

<style scoped lang="scss">
.title-logo {
  display: block;
  width: min(100%, var(--title-logo-width, 340px));
  height: var(--title-logo-height, clamp(60px, 10vw, 106px));
  filter: drop-shadow(0 2px 6px rgba(0, 0, 0, 0.6));
}
</style>
