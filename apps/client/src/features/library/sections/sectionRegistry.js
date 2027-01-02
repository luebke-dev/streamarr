// Keep labels and default settings available without loading the section or its form.
import { defineAsyncComponent, h } from 'vue'

// Keep the row's space while loading its module. Without this, every row below
// it can enter the viewport in the same frame and start mounting its cards.
const loadingComponent = {
  inheritAttrs: false,
  render: () => h('div', { class: 'section-placeholder' }),
}
const asyncSection = (loader) => defineAsyncComponent({ loader, delay: 0, loadingComponent })

export const SECTION_LIMITS = { max_items: 100, max_items_per_genre: 50, max_rows: 20 }

export const sectionRegistry = {
  hero_carousel: {
    component: asyncSection(() => import('src/features/library/sections/HeroCarouselSection.vue')),
    label: 'Hero Carousel',
    labelKey: 'pageLayouts.sectionTypes.heroCarousel',
    defaultConfig: { source_type: 'trending', filters: {} },
  },
  genre: {
    component: asyncSection(() => import('src/features/library/sections/GenreSection.vue')),
    label: 'Specific Genre',
    labelKey: 'pageLayouts.sectionTypes.genre',
    defaultConfig: { filters: {}, max_items: 20 },
  },
  all_genres: {
    component: asyncSection(() => import('src/features/library/sections/AllGenresSection.vue')),
    label: 'All Genres',
    labelKey: 'pageLayouts.sectionTypes.allGenres',
    defaultConfig: { filters: {}, max_items_per_genre: 20 },
  },
  list: {
    component: asyncSection(() => import('src/features/library/sections/ListSection.vue')),
    label: 'List',
    labelKey: 'pageLayouts.sectionTypes.list',
    defaultConfig: { filters: {}, max_items: 20, max_rows: 5 },
  },
  dynamic_search: {
    component: asyncSection(() => import('src/features/library/sections/DynamicSearchSection.vue')),
    label: 'Dynamic Search',
    labelKey: 'pageLayouts.sectionTypes.dynamicSearch',
    defaultConfig: { filters: { sort_order: 'desc' }, max_items: 20 },
  },
  latest_items: {
    component: asyncSection(() => import('src/features/library/sections/LatestItemsSection.vue')),
    label: 'Latest Items',
    labelKey: 'pageLayouts.sectionTypes.latestItems',
    defaultConfig: { max_items: 20 },
  },
  continue_watching: {
    component: asyncSection(
      () => import('src/features/library/sections/ContinueWatchingSection.vue'),
    ),
    label: 'Continue Watching',
    labelKey: 'pageLayouts.sectionTypes.continueWatching',
    defaultConfig: {},
  },
  favorites: {
    component: asyncSection(() => import('src/features/library/sections/FavoritesSection.vue')),
    label: 'Favorites',
    labelKey: 'pageLayouts.sectionTypes.favorites',
    defaultConfig: {},
  },
  game_launchers: {
    mediaType: 'GAMES',
    unique: true,
    component: asyncSection(() => import('src/features/gaming/launchers/GameLaunchersSection.vue')),
    label: 'Launchers',
    labelKey: 'launchers.title',
    defaultConfig: {},
  },
  platforms: {
    component: asyncSection(() => import('src/features/library/sections/PlatformsSection.vue')),
    label: 'Platforms',
    labelKey: 'pageLayouts.sectionTypes.platforms',
    defaultConfig: {},
  },
  trailers: {
    component: asyncSection(() => import('src/features/library/sections/TrailersSection.vue')),
    label: 'Trailers',
    labelKey: 'pageLayouts.sectionTypes.trailers',
    defaultConfig: { max_items: 20 },
  },
}

/** Ordered list of section types (drives dropdowns / option lists). */
export const sectionTypes = Object.keys(sectionRegistry)

/** Runtime section component for a type, or null if unknown. */
export function getSectionComponent(type) {
  return sectionRegistry[type]?.component || null
}

/**
 * Human label for a type. Pass a vue-i18n `t` to get the translated label
 * (falls back to the built-in English label); omit it for the raw fallback.
 */
export function getSectionLabel(type, t) {
  const entry = sectionRegistry[type]
  if (!entry) return type
  return t ? t(entry.labelKey, entry.label) : entry.label
}

/** Deep-cloned default config for a type. */
export function getSectionDefaultConfig(type) {
  const entry = sectionRegistry[type]
  return JSON.parse(JSON.stringify(entry?.defaultConfig ?? { filters: {} }))
}

/**
 * Build the `{ value, label }` options for a section-type <q-select>.
 * @param {Function} [t] vue-i18n translate function.
 * @param {object} [layout] Current library, existing sections and edited section.
 */
export function getSectionTypeOptions(t, layout) {
  return sectionTypes
    .filter((type) => {
      if (!layout || layout.section?.section_type === type) return true
      const entry = sectionRegistry[type]
      if (entry.mediaType && layout.mediaType !== entry.mediaType) return false
      if (type === 'platforms' && layout.mediaType && layout.mediaType !== 'GAMES') return false
      if (
        type === 'platforms' &&
        layout.libraries &&
        !layout.libraries.some(({ type }) => type === 'GAMES')
      )
        return false
      if (type === 'trailers' && layout.mediaType === 'MUSIC') return false
      return !entry.unique || !layout.sections?.some((row) => row.section_type === type)
    })
    .map((type) => ({ value: type, label: getSectionLabel(type, t) }))
}
