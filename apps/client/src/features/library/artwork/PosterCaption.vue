<template>
  <div class="poster-caption">
    <strong v-scroll-caption class="caption-line"
      ><span>{{ item.title }}</span></strong
    >
    <div v-scroll-caption class="caption-line ellipsis" :title="credit || undefined">
      <span>{{ caption }}</span>
    </div>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { getItemType, mediaReleaseYear } from 'src/shared/composables/useMediaFormatters'
import { vScrollCaption } from './captionScroll'

const props = defineProps({
  item: { type: Object, required: true },
  subtitle: String,
  credit: String,
})
const caption = computed(() => {
  const year = mediaReleaseYear(props.item)
  const music = ['album', 'song'].includes(getItemType(props.item))
  const details = music ? [props.subtitle, year] : [year || props.subtitle]
  return [...new Set([...details, props.credit].filter(Boolean))].join(' · ')
})
</script>
<style scoped>
.poster-caption {
  min-width: 0;
  padding-top: 8px;
  font-size: 0.92rem;
  line-height: 1.35;
}
.caption-line {
  display: block;
  width: 100%;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
strong {
  font-weight: 600;
}
.ellipsis {
  opacity: 0.7;
  font-size: 0.86em;
  margin-top: 2px;
}
@media (prefers-reduced-motion: no-preference) {
  .caption-line > span {
    display: block;
    width: max-content;
    min-width: 100%;
    text-decoration: inherit;
  }
  .caption-line > span.is-scrolling {
    animation: caption-slide var(--caption-period) linear infinite alternate;
  }
  @keyframes caption-slide {
    0%,
    10% {
      transform: translateX(0);
    }
    90%,
    100% {
      transform: translateX(var(--caption-travel));
    }
  }
}
</style>
