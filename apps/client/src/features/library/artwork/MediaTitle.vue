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
    :loading-show-delay="150"
    no-transition
    @error="failed = src"
  >
    <template #loading>
      <span class="ellipsis full-width" aria-hidden="true">{{ title }}</span>
    </template>
  </ArtworkImage>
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

/* The loading title must disappear as soon as the logo becomes visible. */
.title-logo :deep(.q-img__loading) {
  transition: none;
}
</style>
