<template>
  <div class="media-hero">
    <div class="media-backdrop" :class="{ 'has-art': backdropUrl }" :style="{ minHeight: height }">
      <ArtworkImage v-if="backdropUrl" :src="backdropUrl" class="absolute-full hero-art" no-spinner />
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
          <div
            v-if="posterUrl && !posterUrl.startsWith('/icons/favicon')"
            class="col-auto hero-cover"
          >
            <ArtworkImage :src="posterUrl" class="media-poster-large" :style="posterStyle">
              <template v-slot:error>
                <div class="absolute-full flex flex-center media-placeholder bg-grey-8">
                  <div class="text-center text-white">
                    <q-icon :name="placeholderIcon" size="4em" color="grey-4" />
                    <div class="text-subtitle2 q-mt-sm">{{ title }}</div>
                    <div class="text-caption text-grey-5">{{ placeholderText }}</div>
                  </div>
                </div>
              </template>
            </ArtworkImage>
          </div>

          <!-- Info Section -->
          <div class="col">
            <div class="media-info-hero">
              <!-- Pre-title slot (e.g., show title for season/episode) -->
              <slot name="pre-title"></slot>

              <!-- Main Title -->
              <h1 class="text-white text-h5 q-mt-none q-mb-sm">{{ title }}</h1>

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
                <slot name="meta-chips"></slot>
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
import ArtworkImage from 'src/components/ArtworkImage.vue'
import { computed } from 'vue'

const props = defineProps({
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
    default: 'clamp(340px, 52vh, 680px)',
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
  /**
   * Icon for placeholder when poster fails to load
   */
  placeholderIcon: {
    type: String,
    default: 'mdi-movie',
  },
  /**
   * Text for placeholder when poster fails to load
   */
  placeholderText: {
    type: String,
    default: 'No Image Available',
  },
})

const posterStyle = computed(() => ({
  width: props.posterWidth,
  height: props.posterHeight,
}))
</script>

<style lang="scss" scoped>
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
  padding: 92px var(--library-gutter) 24px;
}
.hero-cover {
  margin-right: clamp(24px, 3vw, 56px);
}
.bg-gradient-overlay {
  background:
    linear-gradient(0deg, #000, #0008 58%, transparent),
    linear-gradient(90deg, #000d, transparent 90%);
}

.media-poster-large {
  border-radius: 16px;
  overflow: hidden;
  box-shadow: 0 20px 40px rgba(0, 0, 0, 0.5);

  :deep(.q-img__image) {
    background: linear-gradient(135deg, #2a2a2a 0%, #1a1a1a 100%);
  }
}

.media-placeholder {
  border-radius: 16px;
}

.media-info-hero {
  h1 {
    font-size: clamp(1.7rem, 3vw, 3.5rem);
    line-height: 1.12;
    font-weight: 700;
    text-wrap: balance;
    overflow-wrap: anywhere;
    text-shadow: 2px 2px 4px rgba(0, 0, 0, 0.8);
  }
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
    font-weight: 600;
    background: rgba(255, 255, 255, 0.1);
    color: white;
    border: 1px solid rgba(255, 255, 255, 0.2);
  }
}

@media (max-width: 768px) {
  .hero-cover {
    display: none;
  }
  .media-backdrop {
    min-height: 0 !important;
    display: block;
  }
  .hero-art {
    position: relative;
    display: block;
    height: auto;
    aspect-ratio: 16 / 9;
  }
  .bg-gradient-overlay {
    background: linear-gradient(180deg, #0007, transparent 32%, transparent 58%, $dark);
    height: auto;
    aspect-ratio: 16 / 9;
    bottom: auto;
  }
  .hero-body {
    padding-block: 72px 12px;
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
