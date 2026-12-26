<template>
  <div
    class="q-pb-md hero-carousel-wrapper"
    @focusin="hasFocus = true"
    @focusout="hasFocus = false"
    @mouseenter="pauseAutoplay"
    @mouseleave="resumeAutoplay"
  >
    <q-carousel
      v-if="!loading && items.length > 0"
      swipeable
      animated
      v-model="slide"
      :autoplay="items.length > 1 && autoplay && !hasFocus"
      ref="carousel"
      infinite
      :height="carouselHeight"
      class="hero-carousel"
    >
      <q-carousel-slide
        v-for="(heroSlide, index) in slides"
        :key="heroSlide.key"
        :name="index + 1"
        class="hero-slide"
        :class="{ 'hero-music': isMusic }"
      >
        <ArtworkImage
          v-if="heroSlide.background"
          eager
          loading="eager"
          :src="heroSlide.background"
          class="hero-art absolute-full"
          :class="{ 'cover-backdrop': heroSlide.cover === heroSlide.background }"
          position="center 35%"
          alt=""
          no-spinner
        />
        <div class="carousel-overlay">
          <div class="carousel-content">
            <div class="carousel-text">
              <div v-if="trendingLabel" class="hero-label">
                <q-icon :name="isMusic ? 'mdi-music' : 'mdi-trending-up'" size="20px" />
                {{ trendingLabel }}
              </div>
              <h1 class="carousel-title" :title="heroSlide.title">
                {{ heroSlide.title }}
              </h1>
              <div v-if="heroSlide.subtitle" class="carousel-subtitle">
                {{ heroSlide.subtitle }}
              </div>
              <p v-if="heroSlide.description && !isMobile" class="carousel-description">
                {{ truncateDescription(heroSlide.description, descriptionLength) }}
              </p>
              <div v-if="heroSlide.releaseDate || heroSlide.rating" class="carousel-meta">
                <span v-if="heroSlide.releaseDate" class="release-year">
                  {{ formatReleaseYear(heroSlide.releaseDate) }}
                </span>
                <span v-if="heroSlide.rating" class="rating">
                  <q-icon name="mdi-star" color="yellow" size="sm" />
                  {{ heroSlide.rating.toFixed(1) }}
                </span>
              </div>
              <div class="carousel-actions">
                <q-btn
                  color="white"
                  text-color="black"
                  unelevated
                  :aria-label="heroSlide.primaryLabel"
                  :round="isMobile"
                  icon="mdi-play"
                  :label="isMobile ? undefined : heroSlide.primaryLabel"
                  @click="$emit('primaryAction', heroSlide.item)"
                  class="hero-btn-primary"
                />
                <q-btn
                  unelevated
                  :aria-label="secondaryButtonLabel"
                  :round="isMobile"
                  icon="mdi-information-outline"
                  :label="isMobile ? undefined : secondaryButtonLabel"
                  @click="$emit('secondaryAction', heroSlide.item)"
                  class="hero-btn-secondary"
                />
              </div>
            </div>
          </div>
          <button
            v-if="isMusic"
            class="hero-cover"
            type="button"
            :aria-label="secondaryButtonLabel + ' · ' + heroSlide.title"
            @click="$emit('secondaryAction', heroSlide.item)"
          >
            <ArtworkImage
              v-if="heroSlide.cover"
              :src="heroSlide.cover"
              fit="contain"
              alt=""
              no-spinner
            >
              <template #error><q-icon name="mdi-album" /></template>
            </ArtworkImage>
            <q-icon v-else name="mdi-album" />
          </button>
        </div>
      </q-carousel-slide>

      <template v-slot:control>
        <q-carousel-control
          v-if="!isMobile && slides.length > 1"
          position="bottom-right"
          :offset="[24, 24]"
          class="hero-carousel-controls"
        >
          <q-btn
            flat
            round
            dense
            color="white"
            icon="mdi-arrow-left"
            :aria-label="$t('remoteControl.previous')"
            @click="$refs.carousel.previous()"
          />
          <q-btn
            flat
            round
            dense
            color="white"
            icon="mdi-arrow-right"
            :aria-label="$t('remoteControl.next')"
            @click="$refs.carousel.next()"
          />
        </q-carousel-control>
      </template>
    </q-carousel>

    <div
      v-else-if="loading"
      :style="{ height: carouselHeight }"
      class="hero-carousel-skeleton overflow-hidden"
    >
      <q-skeleton
        type="rect"
        width="100%"
        height="100%"
        animation="wave"
        class="hero-skeleton-bg"
      />
    </div>

    <div v-else class="flex flex-center q-pa-xl">
      <div class="text-center">
        <q-icon :name="emptyIcon" size="4em" color="grey-5" />
        <div class="text-grey-5 q-mt-md">{{ emptyMessage }}</div>
      </div>
    </div>
  </div>
</template>

<script>
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { ref, computed, watch } from 'vue'
import { useQuasar } from 'quasar'
import {
  getTmdbImageUrl,
  getArtworkImageUrl,
  getMediaImageUrl,
} from 'src/shared/composables/useMediaFormatters'
import { overlayServeUrl } from 'src/shared/utils/posterUrls'

export default {
  name: 'HeroCarousel',
  components: { ArtworkImage },
  emits: ['primaryAction', 'secondaryAction', 'active-item'],
  props: {
    items: {
      type: Array,
      default: () => [],
    },
    loading: {
      type: Boolean,
      default: false,
    },
    itemType: {
      type: String,
      default: 'movie',
      validator: (value) => ['movie', 'show', 'game', 'music', 'mixed'].includes(value),
    },
    trendingLabel: {
      type: String,
      default: 'Trending Now',
    },
    primaryButtonLabel: {
      type: String,
      default: 'Watch Now',
    },
    primaryButtonLabelFn: {
      type: Function,
      default: null,
    },
    subtitleFn: {
      type: Function,
      default: null,
    },
    secondaryButtonLabel: {
      type: String,
      default: 'More Info',
    },
    emptyIcon: {
      type: String,
      default: 'movie',
    },
    emptyMessage: {
      type: String,
      default: 'No trending items available',
    },
  },
  setup(props, { emit }) {
    const $q = useQuasar()
    const slide = ref(1)
    const hasFocus = ref(false)
    const autoplay = ref(true)

    watch(
      () => props.items,
      (items) => {
        if (slide.value > items.length) {
          slide.value = 1
        }
      },
    )

    // Let the section request progress for the displayed title only.
    watch(
      () => props.items[slide.value - 1],
      (item) => {
        if (item) emit('active-item', item)
      },
      { immediate: true },
    )

    // Responsive breakpoints
    const isMobile = computed(() => $q.screen.lt.md)
    const isTablet = computed(() => $q.screen.md)
    const isMusic = computed(() => props.itemType === 'music')
    const carouselHeight = computed(() => {
      if (isMusic.value && $q.screen.lt.sm) return 'clamp(340px, 46vh, 440px)'
      return isMobile.value ? 'clamp(260px, 40vh, 400px)' : 'clamp(360px, 48vh, 660px)'
    })

    // Dynamic description length based on screen size
    const descriptionLength = computed(() => {
      if (isMobile.value) return 150
      if (isTablet.value) return 200
      return 250
    })

    // Pause autoplay on hover
    function pauseAutoplay() {
      autoplay.value = false
    }

    // Resume autoplay when mouse leaves
    function resumeAutoplay() {
      autoplay.value = true
    }

    // Get item title based on type
    function getItemTitle(item) {
      switch (props.itemType) {
        case 'movie':
          return item.title
        case 'show':
          return item.name || item.title
        case 'game':
          return item.name || item.title
        case 'mixed':
          // For mixed content, use the item's type property to determine the correct field
          if (item.type === 'movie') {
            return item.title
          } else if (item.type === 'show') {
            return item.name || item.title
          } else if (item.type === 'game') {
            return item.name || item.title
          }
          return item.title || item.name
        default:
          return item.title || item.name
      }
    }

    // Get item description based on type
    function getItemDescription(item) {
      // Try multiple possible description fields
      const description = item.description || item.overview || item.summary || item.synopsis || ''

      switch (props.itemType) {
        case 'movie':
          return description || item.overview
        case 'show':
          return description || item.overview
        case 'game':
          return description || item.summary
        case 'mixed':
          if (item.type === 'game') {
            return description || item.summary
          }
          return description || item.overview
        default:
          return description
      }
    }

    // Get item release date based on type
    function getItemReleaseDate(item) {
      switch (props.itemType) {
        case 'movie':
          return item.release_date
        case 'show':
          return item.first_air_date
        case 'game':
          return item.first_release_date
        case 'mixed':
          if (item.type === 'movie') {
            return item.release_date
          } else if (item.type === 'show') {
            return item.first_air_date
          } else if (item.type === 'game') {
            return item.first_release_date
          }
          return item.release_date || item.first_air_date || item.first_release_date
        default:
          return item.release_date || item.first_air_date || item.first_release_date
      }
    }

    // Get item rating based on type
    function getItemRating(item) {
      switch (props.itemType) {
        case 'movie':
          return item.vote_average
        case 'show':
          return item.vote_average
        case 'game':
          return item.rating
        case 'mixed':
          if (item.type === 'game') {
            return item.rating
          }
          return item.vote_average
        default:
          return item.vote_average || item.rating
      }
    }

    // Format release date to year only
    function formatReleaseYear(dateString) {
      if (!dateString) return 'TBA'

      // Handle UNIX timestamp (games)
      if (typeof dateString === 'number') {
        return new Date(dateString * 1000).getFullYear().toString()
      }

      // Handle date string
      return new Date(dateString).getFullYear().toString()
    }

    // Truncate description for hero section
    function truncateDescription(text, maxLength) {
      if (!text) return ''
      if (text.length <= maxLength) return text
      return text.substring(0, maxLength).trim() + '...'
    }

    function getSlideBackgroundImage(item) {
      if (item.backdrop_path || item.poster_path) {
        const overlay = overlayServeUrl(item, item.backdrop_path ? 'BACKDROP' : 'POSTER')
        return overlay || getTmdbImageUrl(item.backdrop_path || item.poster_path, 'w1280')
      }

      // For raw IGDB items - use screenshot or artwork
      if (item.screenshots && item.screenshots.length > 0) {
        return `https:${item.screenshots[0].url.replace('t_thumb', 't_screenshot_big')}`
      }

      if (item.artworks && item.artworks.length > 0) {
        return `https:${item.artworks[0].url.replace('t_thumb', 't_1080p')}`
      }

      return getArtworkImageUrl(item.cover_url || item.poster_url)
    }

    // Precompute each slide's derived fields once per items/breakpoint change so
    // image URLs and labels aren't recomputed for every slide on
    // every re-render (viewport changes, autoplay ticks, parent re-renders).
    const slides = computed(() =>
      props.items.map((item) => {
        const title = getItemTitle(item)
        const cover = isMusic.value
          ? getMediaImageUrl(item, { preferBackdrop: false, fallback: null, width: 'w500' })
          : null
        return {
          key: item.guid,
          item,
          title,
          cover,
          subtitle: props.subtitleFn ? props.subtitleFn(item) : null,
          description: isMusic.value ? null : getItemDescription(item),
          background: isMusic.value && !item.backdrop_path ? cover : getSlideBackgroundImage(item),
          releaseDate: isMusic.value ? null : getItemReleaseDate(item),
          rating: isMusic.value ? null : getItemRating(item),
          primaryLabel: props.primaryButtonLabelFn
            ? props.primaryButtonLabelFn(item)
            : props.primaryButtonLabel,
        }
      }),
    )

    return {
      slide,
      slides,
      isMusic,
      autoplay,
      hasFocus,
      isMobile,
      isTablet,
      carouselHeight,
      descriptionLength,
      pauseAutoplay,
      resumeAutoplay,
      formatReleaseYear,
      truncateDescription,
    }
  },
}
</script>

<style lang="scss" scoped>
.hero-carousel-wrapper {
  max-width: var(--library-width);
  margin: 0 auto;
  padding-bottom: clamp(18px, 2vw, 36px);
}
.hero-carousel,
.hero-skeleton-bg {
  background: #141414;
}
.hero-art {
  position: absolute;
  height: 100%;
  @media (min-width: 2881px) {
    box-shadow: inset -180px 0 130px -90px black;
  }
}
.cover-backdrop {
  filter: blur(28px) brightness(0.75);
  transform: scale(1.16);
}
.hero-music .carousel-title {
  -webkit-line-clamp: 3;
}
@media (min-width: 1024px) {
  .hero-music .carousel-content {
    width: min(55%, 760px);
  }
}
.hero-cover {
  position: absolute;
  right: calc(var(--library-gutter) + clamp(106px, 8vw, 200px));
  height: min(78%, 29vw);
  aspect-ratio: 1;
  border: 0;
  border-radius: 12px;
  padding: 0;
  overflow: hidden;
  background: #171717;
  color: #ffffff70;
  font-size: 4rem;
  cursor: pointer;
  box-shadow: 0 10px 38px #0007;
  .q-img {
    display: block;
    height: 100%;
  }
  &:focus-visible {
    outline: 2px solid white;
    outline-offset: 3px;
  }
}
.carousel-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  padding: 0 var(--library-gutter);
  background:
    linear-gradient(0deg, #000, transparent 38%),
    linear-gradient(90deg, #000f, #000a 34%, transparent 82%);
}
.carousel-content {
  width: min(58%, 760px);
  color: white;
  text-shadow: 0 1px 5px #000b;
}
.hero-label,
.carousel-meta,
.carousel-actions {
  display: flex;
  align-items: center;
  gap: 14px;
}
.hero-label {
  gap: 8px;
  font-weight: 600;
  margin-bottom: 12px;
}
.carousel-title,
.carousel-description {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
  overflow-wrap: anywhere;
}
.carousel-title {
  margin: 0;
  font-size: clamp(2rem, min(4vw, 6vh), 4.5rem);
  line-height: 1.08;
  text-wrap: balance;
  letter-spacing: -0.025em;
  font-weight: 700;
}
.carousel-description,
.carousel-subtitle {
  margin: 12px 0 0;
  font-size: clamp(1rem, 1.1vw, 1.2rem);
  line-height: 1.45;
  max-width: 60ch;
  color: #eee;
}
.carousel-subtitle {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.carousel-meta {
  margin-top: 12px;
  font-weight: 500;
}
.carousel-actions {
  margin-top: 20px;
  text-shadow: none;
  .q-btn {
    min-height: 44px;
    border-radius: 8px;
    text-transform: none;
    font-size: 1rem;
    font-weight: 600;
  }
}
.hero-btn-secondary {
  background: #ffffff30;
  backdrop-filter: blur(12px);
}
.hero-carousel-controls {
  display: flex;
  gap: 8px;
  right: var(--library-gutter) !important;
  .q-btn {
    background: #0008;
  }
}
@media (max-width: 1023px) {
  .carousel-overlay {
    align-items: flex-end;
    padding-bottom: 12px;
    background: linear-gradient(0deg, black, #000a 42%, transparent);
  }
  .carousel-content {
    width: 100%;
  }
  .carousel-title {
    font-size: clamp(1.6rem, 5vw, 2.25rem);
  }
  .carousel-actions {
    margin-top: 12px;
  }
  .carousel-actions .q-btn {
    min-width: 44px;
    border-radius: 50%;
  }
  .hero-music {
    .carousel-overlay {
      background: linear-gradient(0deg, #000, #000a 42%, #0005);
    }
    .carousel-content {
      width: 60%;
    }
    .hero-cover {
      right: var(--library-gutter);
      align-self: center;
    }
  }
}
@media (max-width: 599px) {
  .hero-music {
    .carousel-overlay {
      flex-direction: column-reverse;
      align-items: center;
      gap: 12px;
      padding-top: 16px;
    }
    .carousel-content {
      width: 100%;
    }
    .carousel-title {
      font-size: clamp(1.45rem, 6vw, 1.8rem);
    }
    .hero-cover {
      position: static;
      height: 52%;
      min-height: 0;
      max-height: 52%;
      margin-block: auto;
    }
    .hero-label {
      margin-bottom: 6px;
    }
    .carousel-subtitle {
      margin-top: 6px;
    }
  }
}
</style>
