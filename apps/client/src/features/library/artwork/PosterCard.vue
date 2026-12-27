<template>
  <PosterFrame
    :media="media"
    :content-rating="contentRating"
    :min-age="minAge"
    :title="title"
    :image-url="imageUrl"
    :actions-disabled="!clickable || couchDecorative"
    @details="handleClick"
    :class="[cardClass, { 'couch-focused': couchFocused }]"
    :role="clickable ? 'button' : undefined"
    :tabindex="clickable ? 0 : undefined"
    :data-couch-item="couchId || (clickable ? title : undefined)"
    :aria-label="title"
    :data-couch-decorative="couchDecorative ? 'true' : undefined"
    :aria-current="couchFocused ? 'true' : undefined"
    @click="handleClick"
    @keydown.enter="handleClick"
    @keydown.space.prevent="handleClick"
  >
    <template #default>
      <slot v-if="$slots.artwork" name="artwork" />
      <PosterFallback
        v-else-if="!imageUrl || imageUrl === failedUrl || imageUrl.startsWith('/icons/favicon')"
        :media="media"
        :type="type"
      />
      <ArtworkImage
        v-else
        @error="failedUrl = imageUrl"
        :src="imageUrl"
        :alt="title"
        :class="imageClass"
        spinner
        spinner-color="primary"
      >
        <div
          v-if="
            type !== 'person' &&
            (status || rating || friendWatchers?.length || $slots['overlay-content'])
          "
          class="absolute-bottom poster-overlay"
        >
          <slot name="overlay-content" />

          <!-- Status chip for shows -->
          <div v-if="status" class="text-caption">
            <q-chip
              :label="status"
              :color="getStatusColor(status)"
              text-color="white"
              size="sm"
              class="q-mt-xs"
            />
          </div>

          <!-- Rating for games -->
          <div v-if="rating" class="text-caption">
            <q-icon name="mdi-star" size="xs" color="yellow" />
            {{ Math.round(rating) }}/100
          </div>

          <!-- Friends-watching attribution -->
          <div
            v-if="friendWatchers && friendWatchers.length"
            class="text-caption q-mt-xs friend-watchers"
          >
            <q-icon name="mdi-account-group" size="xs" class="q-mr-xs" />
            {{ friendWatchersLabel }}
          </div>
        </div>
      </ArtworkImage>
    </template>
    <template #actions><slot name="actions" /></template>
  </PosterFrame>
</template>

<script>
import PosterFrame from './PosterFrame.vue'
import { isSquarePoster } from 'src/shared/composables/useMediaFormatters'
import PosterFallback from './PosterFallback.vue'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

export default {
  name: 'PosterCard',
  components: {
    ArtworkImage,
    PosterFrame,
    PosterFallback,
  },
  props: {
    media: Object,
    /**
     * Identity for couch mode, so a controller can focus this card.
     *
     * Optional: a card without it is simply not reachable by controller, which
     * is the right default for a decorative or non-navigable tile.
     */
    couchId: {
      type: String,
      default: null,
    },
    /** Occupies space but is not reachable — a header, a spacer. */
    couchDecorative: {
      type: Boolean,
      default: false,
    },
    /** Whether couch mode currently has the focus on this card. */
    couchFocused: {
      type: Boolean,
      default: false,
    },
    // Required props
    title: {
      type: String,
      required: true,
    },
    imageUrl: {
      type: String,
      default: null,
    },

    // Content type - affects styling and placeholder icon
    type: {
      type: String,
      required: true,
      validator: (value) =>
        ['movie', 'show', 'game', 'music', 'artist', 'album', 'song', 'book', 'person'].includes(
          value,
        ),
    },

    // Optional props
    status: {
      type: String,
      default: null,
    },
    rating: {
      type: Number,
      default: null,
    },
    friendWatchers: {
      type: Array,
      default: null,
    },

    // Parental-control certification fields from the backend (both optional)
    contentRating: {
      type: String,
      default: null,
    },
    minAge: {
      type: Number,
      default: null,
    },

    // Styling variants
    variant: {
      type: String,
      default: 'default',
      validator: (value) => ['default', 'compact'].includes(value),
    },

    // Click handler
    clickable: {
      type: Boolean,
      default: true,
    },
  },

  emits: ['click'],

  setup(props, { emit }) {
    const { t } = useI18n()

    const friendWatchersLabel = computed(() => {
      const watchers = props.friendWatchers
      if (!watchers || !watchers.length) return ''
      const first = watchers[0]?.display_name || 'Friend'
      if (watchers.length === 1) {
        return t('recs.friends_watched_by', { names: first })
      }
      return t('recs.friends_and_n_more', {
        name: first,
        count: watchers.length - 1,
      })
    })

    const failedUrl = ref(null)
    const cardClass = computed(() => {
      const baseClass = 'poster-card'
      const typeClass = `${props.type}-card`
      const variantClass = props.variant === 'compact' ? 'poster-card--compact' : ''
      const clickableClass = props.clickable ? 'cursor-pointer' : ''
      const squareClass = isSquarePoster(props.type) ? 'poster-card--square' : ''

      return [baseClass, typeClass, variantClass, clickableClass, squareClass, 'q-mb-md']
    })

    const imageClass = computed(() => {
      const baseClass = 'poster-image'
      const typeClass = `${props.type}-${props.type === 'show' ? 'poster' : props.type === 'game' ? 'cover' : 'poster'}`

      return [baseClass, typeClass]
    })

    // Get status color for shows
    function getStatusColor(status) {
      switch (status?.toLowerCase()) {
        case 'returning series':
        case 'in production':
          return 'positive'
        case 'ended':
        case 'canceled':
          return 'negative'
        case 'pilot':
          return 'warning'
        default:
          return 'info'
      }
    }

    // Handle click events
    function handleClick() {
      if (props.clickable) {
        emit('click')
      }
    }

    return {
      failedUrl,
      cardClass,
      imageClass,
      getStatusColor,
      handleClick,
      friendWatchersLabel,
    }
  },
}
</script>

<style lang="scss" scoped>
/*
  The focus ring for couch mode.

  Without it the mode would move an invisible cursor: `focusId` changed, the shell
  moved its grid, and nothing on screen said where the focus was. A controller
  user would be pressing buttons blind.

  An outline rather than a colour change: it does not shift the layout, and it
  works over artwork that may be any colour.
*/
.poster-card.couch-focused {
  outline: 3px solid var(--q-primary, #1976d2);
  outline-offset: 3px;
  border-radius: 4px;
}
.poster-card:has(.poster-overlay):is(:hover, :focus-visible, [data-tv-focus]) :deep(.file-badges) {
  bottom: auto;
  top: 8px;
  max-width: 62%;
  flex-wrap: wrap;
  row-gap: 2px;
}
.poster-card {
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(255, 255, 255, 0.1);
  border-radius: 12px;
  overflow: hidden;
  transition: all 0.3s cubic-bezier(0.25, 0.46, 0.45, 0.94);
  position: relative;
  aspect-ratio: 2 / 3;
  width: 100%;

  &:hover,
  &:focus-visible,
  &[data-tv-focus] {
    transform: scale(1.025);
    z-index: 10;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.4);
    background: rgba(255, 255, 255, 0);

    .poster-overlay {
      opacity: 1;
    }
  }
}

// Square aspect ratio for music types (album covers are square)
.poster-card--square {
  aspect-ratio: 1 / 1;
}

// Default styling for movies, shows, and games
.movie-card,
.show-card,
.game-card {
  .poster-overlay {
    padding: 16px;
  }
}

// Music cards — square with cover art styling
.music-card,
.artist-card,
.album-card,
.song-card {
  .poster-overlay {
    padding: 12px;
  }
}

.poster-image {
  border-radius: 8px;
  overflow: hidden;
  position: relative;
  background: linear-gradient(135deg, #1a1a1a 0%, #333 100%);
  height: 100%;

  // Ensure consistent aspect ratio
  .q-img__container {
    background: inherit;
  }

  // Style for loading/error states
  .q-img__loading,
  .q-img__error {
    background: inherit;
    color: rgba(255, 255, 255, 0.6);
  }
}

// Game covers have different aspect ratio
.game-cover {
  height: 100%;
  width: 100%;

  // Ensure images fill the card completely
  :deep(.q-img__image) {
    object-fit: contain !important;
  }

  :deep(.q-img__container) {
    background: #1a1a1a;
  }
}

// Movie and show posters
.movie-poster,
.show-poster {
  height: 100%;
  width: 100%;

  // Ensure images fill the card completely
  :deep(.q-img__image) {
    object-fit: cover !important;
  }

  :deep(.q-img__container) {
    background: #1a1a1a;
  }
}

.poster-overlay {
  background: linear-gradient(
    0deg,
    rgba(0, 0, 0, 0.95) 0%,
    rgba(0, 0, 0, 0.7) 50%,
    rgba(0, 0, 0, 0.2) 80%,
    transparent 100%
  );
  opacity: 0;
  transition: opacity 0.3s ease;
}

// Compact variant
.poster-card--compact {
  .poster-overlay {
    padding: 8px;

    .text-caption {
      font-size: 0.7rem;
    }
  }
}

// Responsive adjustments
@media (max-width: 768px) {
  .poster-card:hover {
    transform: scale(1.02);
  }
}
</style>
