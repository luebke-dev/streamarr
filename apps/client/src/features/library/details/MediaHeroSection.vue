<template>
  <div
    class="media-hero"
    :class="{
      'portrait-hero': hasPoster && !music && (media || seasonShow || game),
      'record-hero': music,
    }"
  >
    <div
      class="media-backdrop"
      :class="{ 'has-art': backdropUrl || live || video }"
      :style="{ minHeight: height }"
    >
      <div
        v-if="backdropUrl || live || video"
        :key="live?.session_id"
        class="absolute-full hero-surface"
        :class="{ 'with-game': live }"
      >
        <ArtworkImage
          v-if="backdropSource"
          :src="backdropSource"
          :ratio="16 / 9"
          @error="failedBackdrop = backdropSource"
          class="absolute-full hero-art"
          :position="seasonShow ? 'center 15%' : 'center center'"
          no-spinner
          :no-transition="!!live"
        />
        <LiveGamePreview
          v-if="live?.preview_ticket"
          :key="live.session_id"
          :session-id="live.session_id"
          :ticket="live.preview_ticket"
          :still="live.preview_views?.hero === 'still'"
          hero
        />
        <LiveMediaPreview
          v-else-if="video && media?.guid"
          :key="media.guid"
          :hero-guid="media.guid"
        />
      </div>
      <div class="absolute-full bg-gradient-overlay"></div>

      <!-- Back button slot (top-left) -->
      <div class="absolute-top-left q-pa-md">
        <slot name="back-button"></slot>
      </div>

      <!-- Previous navigation (left center) -->
      <div class="absolute-left-center">
        <slot name="prev-navigation"></slot>
      </div>

      <!-- Next navigation (right center) -->
      <div class="absolute-right-center">
        <slot name="next-navigation"></slot>
      </div>

      <div class="hero-body">
        <div class="row items-end">
          <!-- Poster/Still Image -->
          <div v-if="hasPoster" class="col-auto hero-cover">
            <PosterFrame
              :media="media"
              class="hero-poster"
              :style="posterStyle"
              actions-disabled
              flat
            >
              <ArtworkImage
                v-if="hasArtwork"
                :src="posterSource"
                :alt="title"
                :ratio="music ? 1 : 2 / 3"
                class="media-poster-large full-width"
                @error="failedPoster = posterUrl"
              >
                <template #error>
                  <PosterFallback class="absolute-full" :media="media" />
                </template>
              </ArtworkImage>
              <PosterFallback
                v-else
                :media="media"
                :style="{ aspectRatio: music ? '1' : '2 / 3' }"
              />
            </PosterFrame>
          </div>

          <!-- Info Section -->
          <div class="col">
            <div class="media-info-hero">
              <!-- Pre-title slot (e.g., show title for season/episode) -->
              <slot name="pre-title"></slot>

              <!-- Main Title -->
              <h1 class="text-white text-h5 q-mt-none q-mb-sm">
                <ArtworkImage
                  v-if="logoPath && failedLogo !== logoPath"
                  :src="getTmdbImageUrl(logoPath, 'w500')"
                  :alt="title"
                  class="title-logo"
                  fit="contain"
                  position="left center"
                  no-spinner
                  @error="failedLogo = logoPath"
                />
                <template v-else>{{ title }}</template>
              </h1>

              <!-- Original Title -->
              <div
                class="text-grey-3 text-h6 q-mb-sm"
                v-if="originalTitle && originalTitle !== title"
              >
                {{ originalTitle }}
              </div>

              <!-- Tagline -->
              <div class="text-grey-3 text-caption q-mb-md" v-if="tagline">{{ tagline }}</div>

              <!-- Meta Chips Slot -->
              <div class="media-meta q-mb-md">
                <slot name="meta-chips" :has-poster="hasPoster"></slot>
              </div>

              <!-- Action Buttons Slot -->
              <div class="media-actions">
                <slot name="actions"></slot>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import LiveGamePreview from 'src/features/gaming/sessions/LiveGamePreview.vue'
import PosterFallback from '../artwork/PosterFallback.vue'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import LiveMediaPreview from '../home/LiveMediaPreview.vue'
import PosterFrame from 'src/features/library/artwork/PosterFrame.vue'
import { computed, ref } from 'vue'
import { getTmdbImageUrl } from 'src/shared/composables/useMediaFormatters'

const failedLogo = ref(null)
const props = defineProps({
  media: Object,
  logoPath: String,
  seasonShow: Object,
  game: Boolean,
  gamePreview: Object,
  video: Boolean,
  music: Boolean,
  /**
   * URL for the backdrop image
   */
  backdropUrl: {
    type: String,
    default: null,
  },
  /**
   * URL for the poster image
   */
  posterUrl: {
    type: String,
    default: null,
  },
  /**
   * Main title to display
   */
  title: {
    type: String,
    required: true,
  },
  /**
   * Original title (shown if different from title)
   */
  originalTitle: {
    type: String,
    default: null,
  },
  /**
   * Tagline to display
   */
  tagline: {
    type: String,
    default: null,
  },
  /**
   * Height of the hero section
   */
  height: {
    type: String,
    default: 'clamp(360px, 48vh, 610px)',
  },
  /**
   * Width of the poster image
   */
  posterWidth: {
    type: String,
    default: '150px',
  },
  /**
   * Height of the poster image
   */
  posterHeight: {
    type: String,
    default: '225px',
  },
})

const hasArtwork = computed(
  () => !!props.posterUrl && !props.posterUrl.startsWith('/icons/favicon'),
)
const hasPoster = computed(() => hasArtwork.value || !!props.media?.guid)

// Fall back to the original series art through the image cache if an
// authenticated overlay request or its image decode fails.
const failedPoster = ref(null)
const failedBackdrop = ref(null)
const posterSource = computed(() =>
  failedPoster.value === props.posterUrl && props.seasonShow?.poster_path
    ? getTmdbImageUrl(props.seasonShow.poster_path, 'w780')
    : props.posterUrl,
)
const live = computed(() => props.game && props.gamePreview)
const backdropSource = computed(() => {
  const snapshot = live.value?.preview
  if (snapshot) {
    const url = 'data:image/jpeg;base64,' + snapshot
    if (failedBackdrop.value !== url) return url
  }
  return failedBackdrop.value === props.backdropUrl && props.seasonShow?.backdrop_path
    ? getTmdbImageUrl(props.seasonShow.backdrop_path, 'w1280')
    : props.backdropUrl
})

const posterStyle = computed(() => ({
  width: props.posterWidth,
  height: props.posterHeight,
}))
</script>

<style lang="scss" scoped>
.title-logo {
  width: min(100%, 340px);
  height: clamp(60px, 10vw, 106px);
  filter: drop-shadow(0 2px 6px rgba(0, 0, 0, 0.6));
}

.media-hero {
  position: relative;
  max-width: var(--library-width);
  margin: 0 auto;
  overflow: hidden;
}

.media-backdrop {
  position: relative;
  display: flex;
  align-items: flex-end;
}
.hero-art {
  height: 100%;
}
.hero-body {
  position: relative;
  width: 100%;
  max-width: 1740px;
  margin-inline: auto;
  padding: 88px var(--library-gutter) 8px;
}
.hero-cover {
  margin-right: clamp(24px, 2.4vw, 44px);
}
.bg-gradient-overlay {
  background:
    linear-gradient(0deg, #000, #0008 58%, transparent),
    linear-gradient(90deg, #000d, transparent 90%);
}

.hero-poster {
  border-radius: 16px;
  overflow: hidden;
  box-shadow: 0 20px 40px rgba(0, 0, 0, 0.5);

  .media-poster-large {
    height: 100%;
  }
  :deep(.q-img__image) {
    background: linear-gradient(135deg, #2a2a2a 0%, #1a1a1a 100%);
  }
}

.media-info-hero {
  max-width: 850px;
  h1 {
    font-size: clamp(2rem, 3.6vw, 4rem);
    letter-spacing: -0.035em;
    line-height: 1.12;
    font-weight: 700;
    text-wrap: balance;
    overflow-wrap: anywhere;
    text-shadow: 2px 2px 4px rgba(0, 0, 0, 0.8);
  }
}

// Keep game text visible. Shade only the regions with foreground controls.
.with-game + .bg-gradient-overlay {
  background:
    linear-gradient(0deg, #000e, transparent 56%), linear-gradient(90deg, #0009, transparent 64%);
}

// Back button styling
.absolute-top-left {
  z-index: 10;
  background: transparent !important;
  pointer-events: none;

  :deep(.q-btn) {
    pointer-events: auto;
  }

  :deep(.no-background) {
    background: transparent !important;

    &::before {
      display: none !important;
    }

    &:hover {
      background: rgba(255, 255, 255, 0.1) !important;
    }
  }
}

// Navigation buttons (left/right)
.absolute-left-center,
.absolute-right-center {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 10;
  background: transparent !important;
  pointer-events: none;

  :deep(.q-btn) {
    pointer-events: auto;
    background: transparent !important;

    &::before {
      display: none !important;
    }

    &:hover {
      background: rgba(255, 255, 255, 0.1) !important;
    }
  }
}

.absolute-left-center {
  left: 16px;
}

.absolute-right-center {
  right: 16px;
}

// Action buttons styling
.media-actions {
  :deep(.q-btn) {
    text-transform: none;
    font-weight: 600;

    &.q-btn--outline {
      border-width: 2px;
    }
  }
}

// Chip styling for meta section
.media-meta {
  :deep(.q-chip) {
    margin: 0;
    background: #ffffff14 !important;
    color: #e2e8f0 !important;
    font-size: 13px;
    font-weight: 500;
    border-radius: 6px;
    max-width: 100%;
  }
}

// An album cover is square. Keep the whole artwork legible in front of its tint.
.record-hero {
  .hero-art {
    filter: blur(28px) brightness(0.7);
    transform: scale(1.09);
  }
  .hero-body {
    padding-block: 84px 18px;
  }
  .media-info-hero h1 {
    font-size: clamp(2rem, 4vw, 4.2rem);
  }
}
@media (max-width: 768px) {
  .hero-cover {
    display: none;
  }
  .record-hero {
    .hero-surface,
    .bg-gradient-overlay {
      position: absolute;
      inset: 0;
      height: 100%;
    }
    .bg-gradient-overlay {
      aspect-ratio: auto;
      background: linear-gradient(180deg, #0002, #000e 86%, #000);
    }
    .hero-body,
    .has-art .hero-body {
      margin: 0;
      padding-block: 26px 8px;
    }
    // With no cover the credit is the first row below the back button.
    .hero-body:not(:has(.hero-cover)) {
      padding-top: 68px;
    }
    .hero-cover {
      display: flex;
      justify-content: center;
      width: 100%;
      margin: 0 0 22px;
    }
    .hero-poster {
      width: clamp(128px, 45vw, 230px) !important;
      height: auto !important;
      border-radius: 12px;
    }
    .media-info-hero h1 {
      font-size: clamp(24px, 6.6vw, 32px);
    }
  }
  .record-hero .hero-cover + .col,
  .portrait-hero .hero-cover + .col {
    flex: 0 0 100%;
    width: 100%;
  }
  .portrait-hero .hero-cover {
    display: block;
    width: 100%;
    margin: 0 0 12px;
  }
  .portrait-hero .hero-poster {
    width: clamp(92px, 25vw, 116px) !important;
    height: auto !important;
    border-radius: 8px;
  }
  .portrait-hero .has-art .hero-body {
    margin-top: clamp(-120px, -24vw, -80px);
  }
  .media-backdrop {
    min-height: 0 !important;
    display: block;
  }
  .hero-surface {
    position: relative;
    aspect-ratio: 16 / 9;
    width: 100%;
    height: auto;
  }
  .with-game + .bg-gradient-overlay {
    background: linear-gradient(180deg, #0005, transparent 20%, transparent 76%, #000b);
  }
  .portrait-hero .with-game ~ .hero-body {
    margin-top: -28px;
  }
  .bg-gradient-overlay {
    background: linear-gradient(180deg, #0007, transparent 32%, transparent 58%, $dark);
    height: auto;
    aspect-ratio: 16 / 9;
    bottom: auto;
  }
  .hero-body {
    padding-block: 72px 0;
  }
  .has-art .hero-body {
    margin-top: -36px;
    padding-top: 0;
  }
  .media-info-hero h1 {
    font-size: clamp(1.55rem, 6vw, 2rem);
    letter-spacing: -0.02em;
  }
  .media-meta :deep(.q-chip) {
    margin: 0;
    font-size: 13px;
    font-weight: 500;
    background: #ffffff19 !important;
    border: 0;
    border-radius: 6px;
  }
  .absolute-top-left :deep(.q-btn.no-background) {
    background: #0008 !important;
    border-radius: 50%;
    width: 44px;
    height: 44px;
  }
}
</style>
