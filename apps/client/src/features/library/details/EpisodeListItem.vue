<template>
  <q-card
    flat
    class="episode-card cursor-pointer"
    :class="{ current }"
    tabindex="0"
    role="link"
    :aria-current="current ? 'step' : undefined"
    @keydown.enter.self.prevent="$emit('view-child', episode)"
    @click="$emit('view-child', episode)"
  >
    <div class="row no-wrap">
      <PosterFrame :media="episode" actions-disabled flat square class="episode-thumbnail">
        <ArtworkImage v-if="image" :src="image" :ratio="16 / 9" class="full-height">
          <template #error>
            <PosterFallback class="absolute-full" type="show" :media="episode" />
          </template>
        </ArtworkImage>
        <PosterFallback v-else class="absolute-full" type="show" :media="episode" />
      </PosterFrame>

      <div class="episode-info col">
        <q-card-section>
          <div class="row items-center justify-between">
            <div class="col">
              <div class="text-h6 text-white q-mb-xs">
                {{
                  episode.sequence_number
                    ? `${episode.sequence_number}. ${episode.title}`
                    : episode.title
                }}
              </div>
              <div v-if="episode.release_date || episode.runtime" class="text-caption text-grey-5">
                <span v-if="episode.release_date">{{ formatFullDate(episode.release_date) }}</span>
                <span v-if="episode.release_date && episode.runtime"> · </span>
                <span v-if="episode.runtime">{{ formatRuntime(episode.runtime) }}</span>
              </div>
            </div>
            <q-btn
              v-if="
                episode.playback_denial ||
                episode.availability_status !== 'unavailable' ||
                episode.files?.length
              "
              :aria-label="
                $t(episode.playback_denial ? 'access.locked' : 'common.play') +
                ' · ' +
                episode.title
              "
              round
              color="primary"
              :icon="episode.playback_denial ? 'mdi-lock-outline' : 'mdi-play'"
              size="md"
              class="q-ml-md"
              @click.stop="$emit('play-episode', episode)"
            />
          </div>
          <div
            v-if="episode.description"
            class="text-body2 text-grey-3 episode-description q-mt-sm"
          >
            {{ episode.description }}
          </div>
        </q-card-section>
      </div>
    </div>
  </q-card>
</template>

<script setup>
import { computed } from 'vue'
import PosterFallback from '../artwork/PosterFallback.vue'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import PosterFrame from 'src/features/library/artwork/PosterFrame.vue'
import { useMediaHelpers } from 'src/features/library/details/useMediaHelpers'

const props = defineProps({
  current: Boolean,
  episode: { type: Object, required: true },
})

defineEmits(['view-child', 'play-episode'])

const { getStillUrl, getPosterUrl, formatFullDate, formatRuntime } = useMediaHelpers()
const image = computed(() => getStillUrl(props.episode) || getPosterUrl(props.episode))
</script>

<style lang="scss" scoped>
.episode-card {
  background: #ffffff07;
  border: 1px solid #ffffff12;
  &.current {
    background: #258dff16;
    border-color: #399afc99;
  }
  &:focus-visible {
    outline: 3px solid white;
    outline-offset: 2px;
  }
  transition: transform 0.2s ease;
  border-radius: 8px;
  overflow: hidden;

  &:hover {
    transform: translateY(-2px);
    box-shadow: 0 8px 16px rgba(0, 0, 0, 0.4);
  }
}

.episode-thumbnail {
  width: 280px;
  min-width: 280px;
  position: relative;
  aspect-ratio: 16 / 9;
}

.episode-info {
  display: flex;
  flex-direction: column;
  justify-content: center;
  min-width: 0;
  overflow-wrap: anywhere;
}

.episode-description {
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  -webkit-box-orient: vertical;
  line-height: 1.5;
}

@media (max-width: 1024px) {
  .episode-thumbnail {
    width: 200px;
    min-width: 200px;
  }
}

@media (max-width: 768px) {
  .episode-thumbnail {
    min-width: 0;
    width: 31%;
  }
  .episode-info .q-card__section {
    padding: 10px;
  }
  .episode-info .text-h6 {
    font-size: 15px;
    line-height: 1.3;
  }
  .episode-description {
    display: none;
  }
  .episode-info .q-btn {
    margin-left: 4px;
  }
}
</style>
