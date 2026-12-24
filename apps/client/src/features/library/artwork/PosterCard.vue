<template>
  <q-card
    ref="card"
    :class="[cardClass, { 'couch-focused': couchFocused }]"
    :role="clickable ? 'button' : undefined"
    :tabindex="clickable ? 0 : undefined"
    :data-couch-item="couchId || (clickable ? title : undefined)"
    :aria-label="title"
    :data-couch-decorative="couchDecorative ? 'true' : undefined"
    :aria-current="couchFocused ? 'true' : undefined"
    @click="handleClick"
    @contextmenu="openActions"
    @keydown.shift.f10="openActions"
    @keydown.enter="handleClick"
    @keydown.space.prevent="handleClick"
  >
    <div
      v-if="!imageUrl || imageUrl === failedUrl || imageUrl.startsWith('/icons/favicon')"
      class="artwork-fallback"
      :style="{ '--cover-hue': coverHue }"
    >
      <q-icon :name="placeholderIcon" size="2.25em" />
      <span v-if="type !== 'person'">{{ title }}</span>
    </div>
    <ArtworkImage
      v-else
      @error="failedUrl = imageUrl"
      :src="imageUrl"
      :alt="title"
      :class="imageClass"
      spinner
      spinner-color="primary"
    >
      <div v-if="type !== 'person'" class="absolute-bottom poster-overlay">
        <div class="text-subtitle2 text-weight-bold">{{ title }}</div>
        <div class="text-caption">{{ subtitle }}</div>

        <!-- Optional additional content slot -->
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

        <!-- Platforms for games -->
        <div v-if="platforms && platforms.length" class="text-caption q-mt-xs">
          <q-icon name="mdi-gamepad-variant" size="xs" class="q-mr-xs" />
          {{ platforms.map((p) => p.name).join(', ') }}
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
    <q-badge v-if="ageBadge" :color="ageBadgeColor" text-color="white" class="age-badge absolute">
      {{ ageBadge }}
    </q-badge>
    <div v-if="badges?.local" class="file-badges">
      <q-icon
        name="mdi-check-circle"
        color="green-4"
        size="14px"
        :aria-label="$t('common.onServer')"
      />
      <span v-if="badges.resolution">{{ badges.resolution }}</span>
      <span v-if="badges.hdr">HDR</span>
      <q-tooltip>{{ $t('common.onServer') }}</q-tooltip>
    </div>
    <q-linear-progress
      v-if="badges?.progress"
      class="absolute-bottom"
      color="primary"
      size="4px"
      :value="badges.progress / 100"
      :aria-label="$t('common.posterProgress')"
    />
    <button
      v-if="actionGuid"
      type="button"
      class="poster-actions"
      aria-haspopup="dialog"
      :aria-label="$t('common.posterActions', { title })"
      @click.stop="openActions"
      @keydown.stop
    >
      <q-icon name="mdi-dots-horizontal" size="21px" />
    </button>
    <PosterActions
      v-if="actionsOpen && actionGuid"
      :key="actionGuid"
      :guid="actionGuid"
      :media="media"
      :title="title"
      :image-url="imageUrl"
      :library="actionLibrary"
      @details="handleClick"
      @close="actionsOpen = false"
    >
      <slot name="actions" />
    </PosterActions>
  </q-card>
</template>

<script>
import { usePosterBadges } from 'src/features/library/artwork/usePosterBadges'
import { libraryForType } from 'src/shared/composables/useMediaFormatters'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { localMediaGuid, isMediaGuid } from 'src/shared/utils/posterUrls'
import { computed, ref, defineAsyncComponent, watch } from 'vue'
import { useI18n } from 'vue-i18n'

export default {
  name: 'PosterCard',
  components: {
    ArtworkImage,
    PosterActions: defineAsyncComponent(() => import('./PosterActions.vue')),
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
    subtitle: {
      type: String,
      default: '',
    },
    status: {
      type: String,
      default: null,
    },
    rating: {
      type: Number,
      default: null,
    },
    platforms: {
      type: Array,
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

    // Computed properties for dynamic styling
    const isMusic = computed(() => ['music', 'artist', 'album', 'song'].includes(props.type))

    const card = ref(null)
    const actionsOpen = ref(false)
    const actionLibrary = computed(() => {
      const item = props.media
      return libraryForType(item?.media_type || item?.type || item?.item_type)
    })
    const actionGuid = computed(() => {
      if (!props.clickable || props.couchDecorative || !actionLibrary.value) return null
      const guid = localMediaGuid(props.media)
      return isMediaGuid(guid) ? guid : null
    })
    watch(actionGuid, () => {
      actionsOpen.value = false
    })
    function openActions(event) {
      if (!actionGuid.value) return
      event.preventDefault()
      actionsOpen.value = true
    }
    const badges = usePosterBadges(card, () => props.media)
    const minimum = computed(() => badges.value?.min_age ?? props.minAge ?? props.media?.min_age)
    const ageBadge = computed(() => {
      const rating =
        badges.value?.content_rating || props.contentRating || props.media?.content_rating
      return rating || (minimum.value != null ? `${minimum.value}+` : null)
    })

    const ageBadgeColor = computed(() => {
      const age = minimum.value
      if (age == null) return 'grey-8'
      if (age >= 18) return 'red-9'
      if (age >= 16) return 'deep-orange-8'
      if (age >= 12) return 'amber-8'
      if (age >= 6) return 'teal-7'
      return 'green-8'
    })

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
    const coverHue = computed(() =>
      Array.from(props.title || '').reduce(
        (value, char) => (value * 31 + char.codePointAt(0)) % 360,
        0,
      ),
    )

    const cardClass = computed(() => {
      const baseClass = 'poster-card'
      const typeClass = `${props.type}-card`
      const variantClass = props.variant === 'compact' ? 'poster-card--compact' : ''
      const clickableClass = props.clickable ? 'cursor-pointer' : ''
      const squareClass = isMusic.value ? 'poster-card--square' : ''

      return [baseClass, typeClass, variantClass, clickableClass, squareClass, 'q-mb-md']
    })

    const imageClass = computed(() => {
      const baseClass = 'poster-image'
      const typeClass = `${props.type}-${props.type === 'show' ? 'poster' : props.type === 'game' ? 'cover' : 'poster'}`

      return [baseClass, typeClass]
    })

    const placeholderIcon = computed(() => {
      switch (props.type) {
        case 'movie':
          return 'mdi-movie'
        case 'show':
          return 'mdi-television'
        case 'game':
          return 'mdi-gamepad-variant'
        case 'music':
        case 'song':
          return 'mdi-music'
        case 'artist':
          return 'mdi-account-music'
        case 'person':
          return 'mdi-account'
        case 'album':
          return 'mdi-album'
        case 'book':
          return 'mdi-book'
        default:
          return 'mdi-image'
      }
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
      card,
      actionsOpen,
      actionGuid,
      actionLibrary,
      openActions,
      badges,
      failedUrl,
      coverHue,
      cardClass,
      imageClass,
      placeholderIcon,
      getStatusColor,
      handleClick,
      friendWatchersLabel,
      ageBadge,
      ageBadgeColor,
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
.file-badges {
  position: absolute;
  left: 7px;
  max-width: calc(100% - 52px);
  flex-wrap: wrap;
  bottom: 9px;
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 3px 6px;
  border-radius: 6px;
  background: rgba(8, 11, 16, 0.86);
  color: white;
  line-height: 1.2;
  font-size: 11px;
  font-weight: 600;
}
.poster-card:is(:hover, :focus-visible, [data-tv-focus]) .file-badges {
  bottom: auto;
  top: 8px;
  max-width: 62%;
  flex-wrap: wrap;
  row-gap: 2px;
}
.poster-actions {
  position: absolute;
  bottom: 7px;
  right: 6px;
  width: 36px;
  height: 36px;
  border: none;
  color: white;
  background: rgba(8, 11, 16, 0.86);
  border-radius: 50%;
  cursor: pointer;
}
@media (hover: hover) and (pointer: fine) {
  .poster-card:not(:hover):not(:focus-within) .poster-actions {
    opacity: 0;
    pointer-events: none;
  }
}
.age-badge {
  top: 8px;
  right: 8px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.5px;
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
    box-shadow: 0 25px 50px rgba(0, 0, 0, 0.9);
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

.artwork-fallback {
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  text-align: center;
  gap: 16px;
  height: 100%;
  padding: 14px;
  background:
    linear-gradient(155deg, transparent 70%, #ffffff08 70% 74%, transparent 74% 77%, #ffffff0a 77%),
    linear-gradient(145deg, hsl(var(--cover-hue) 46% 29%), #141519 87%);
  color: white;
  font-size: clamp(1rem, 1.15vw, 1.35rem);
  font-weight: 600;
  line-height: 1.25;
  overflow-wrap: anywhere;
  .q-icon {
    color: hsl(var(--cover-hue) 58% 80%);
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

    .text-subtitle2 {
      font-size: 0.8rem;
    }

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
