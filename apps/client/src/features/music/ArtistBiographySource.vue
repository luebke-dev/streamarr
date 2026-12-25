<template>
  <div v-if="source" class="biography-source">
    <a :href="source.url" target="_blank" rel="noopener noreferrer">
      {{ $t('artist.wikipediaExcerpt', { language: source.language }) }}
    </a>
    <span aria-hidden="true"> · </span>
    <a
      href="https://creativecommons.org/licenses/by-sa/4.0/"
      target="_blank"
      rel="noopener noreferrer"
    >
      CC BY-SA 4.0
    </a>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { musicTags } from './musicTracks'

const props = defineProps({ artist: { type: Object, required: true } })
const source = computed(() => {
  const tags = musicTags(props.artist)
  if (tags.metadata_provenance?.description !== 'wikipedia') return null
  const { language, page_id: id } = tags.artist_biography || {}
  if (
    typeof language !== 'string' ||
    !/^[a-z]{2,3}$/.test(language) ||
    !Number.isSafeInteger(id) ||
    id < 1
  )
    return null
  return {
    language: language.toUpperCase(),
    url: 'https://' + language + '.wikipedia.org/?curid=' + id,
  }
})
</script>

<style scoped>
.biography-source {
  margin-top: -6px;
  color: #b6becd;
  font-size: 0.84rem;
}
a {
  color: inherit;
  text-underline-offset: 3px;
  text-decoration-color: #ffffff60;
}
a:hover,
a:focus-visible {
  color: white;
}
</style>
