<template>
  <MediaRowSection class="cast-section" :title="$t('common.cast')" :items="credits">
    <template #item="{ item }">
      <RouterLink
        class="cast-card"
        :to="{ name: 'person', params: { guid: item.personGuid } }"
        :data-couch-item="'cast-' + item.guid"
        @keydown.space.prevent="$event.currentTarget.click()"
      >
        <PosterCard
          type="person"
          :title="item.title"
          :image-url="item.portrait"
          :clickable="false"
          aria-hidden="true"
        />
        <PosterCaption :item="item" :credit="item.role" />
      </RouterLink>
    </template>
  </MediaRowSection>
</template>

<script setup>
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import PosterCaption from 'src/components/PosterCaption.vue'
import PosterCard from 'src/components/PosterCard.vue'
import MediaRowSection from 'src/components/sections/MediaRowSection.vue'
import { getArtworkImageUrl } from 'src/composables/useMediaFormatters'

const props = defineProps({
  castMembers: { type: Array, default: () => [] },
})

const credits = computed(() =>
  props.castMembers
    .filter((entry) => entry?.person?.guid && entry.person.name)
    .map(({ guid, person, character, job }) => ({
      guid: guid || person.guid,
      personGuid: person.guid,
      title: person.name,
      role: character || job,
      portrait: getArtworkImageUrl(person.profile_path, { size: 'w342' }),
    })),
)
</script>

<style scoped>
.cast-section {
  margin-top: 2rem;
  width: 100%;
  min-width: 0;
}
.cast-section.detail-cast {
  padding-inline: 0;
  margin-bottom: 0;
}
.cast-card {
  display: block;
  color: inherit;
  text-decoration: none;
  border-radius: 12px;
}
.cast-card .poster-card {
  margin-bottom: 0;
}
.cast-card:is(:focus-visible, [data-tv-focus], .couch-focused) {
  outline: 2px solid white;
  outline-offset: 2px;
}
@media (min-width: 1100px) {
  .cast-section.detail-cast {
    margin-top: 0;
  }
  .detail-cast :deep(.media-item) {
    width: calc((100% - 2rem) / 3);
  }
}
@media (min-width: 1400px) {
  .detail-cast :deep(.media-item) {
    width: calc((100% - 3rem) / 4);
  }
}
</style>
