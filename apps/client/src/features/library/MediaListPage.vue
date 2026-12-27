<template>
  <q-page class="media-list-page">
    <LocalMediaSection v-if="route.meta.localOnly" />
    <!-- Loading layout -->
    <MediaLoadingState v-else-if="loadingLayout" />
    <template v-else-if="emptyReason">
      <SectionRenderer
        v-if="launcherSection"
        eager
        :section="launcherSection"
        :media-type="mediaType"
        @play-item="playItem"
      />
      <MusicMixCards
        v-if="mediaType === MediaTypes.MUSIC && emptyReason === 'metadata'"
        radar-only
      />
      <LibraryEmptyState :media-type="mediaType" :only-metadata="emptyReason === 'metadata'" />
    </template>

    <!-- Render sections from layout config -->
    <template v-else-if="displaySections.length > 0">
      <MusicMixCards v-if="showStandaloneMusicLinks" />
      <div v-if="showStandaloneMusicLinks" class="section-container">
        <MusicLibraryLinks />
      </div>
      <SectionRenderer
        v-for="(section, idx) in displaySections"
        :key="section.guid"
        :section="section"
        :eager="idx < 2"
        :media-type="mediaType"
        @navigate-to-item="navigateToItem"
        @play-item="playItem"
      />
    </template>

    <div v-else class="flex flex-center q-pa-xl">
      <div class="text-center text-grey-5">
        <q-icon name="mdi-view-dashboard-outline" size="4em" />
        <div class="q-mt-md">
          {{ $t('common.noLayoutConfigured', 'No page layout configured') }}
        </div>
      </div>
    </div>
  </q-page>
</template>

<script setup>
import { useContinueSelection } from './home/useContinueSelection'
import MediaLoadingState from 'src/shared/components/MediaLoadingState.vue'
import {
  ref,
  shallowRef,
  computed,
  onMounted,
  onUnmounted,
  watch,
  provide,
  defineAsyncComponent,
} from 'vue'
import { useRoute } from 'vue-router'
import MusicMixCards from 'src/features/music/MusicMixCards.vue'
import MusicLibraryLinks from 'src/features/library/sections/MusicLibraryLinks.vue'
import { MediaTypes } from 'src/features/library/mediaApi'
import { useAuthStore } from 'src/shared/session/auth'
import { loadPageSections } from 'src/features/library/home/homeSections'
import SectionRenderer from 'src/features/library/sections/SectionRenderer.vue'
import { useMediaRowActions } from 'src/features/library/home/useMediaSection'
import { logger } from 'src/shared/utils/logger'

const LibraryEmptyState = defineAsyncComponent(() => import('./LibraryEmptyState.vue'))
const LocalMediaSection = defineAsyncComponent(() => import('./sections/LocalMediaSection.vue'))
const route = useRoute()
const { navigateToItem, playItem } = useMediaRowActions()
const authStore = useAuthStore()
provide('reloadPosterRows', () => {
  if (!route.meta.localOnly) void loadLayout(true)
})

// Layout state
const loadingLayout = ref(false)
const emptyReason = ref(null)
const layoutSections = shallowRef([])
// Check if this is the home page
const isHomePage = computed(() => route.path === '/' || route.meta.isHome)

// Media type from route param (e.g. /movies → 'MOVIES')
const mediaType = computed(() => {
  if (isHomePage.value) return null
  const param = route.params.mediaType
  return param ? param.toUpperCase() : null
})

const isGames = computed(() => mediaType.value === MediaTypes.GAMES)

const displaySections = useContinueSelection(layoutSections, (ids) => {
  if (!route.meta.localOnly) void loadLayout(true, ids)
})
const launcherSection = computed(() =>
  isGames.value ? displaySections.value.find((row) => row.section_type === 'game_launchers') : null,
)
const showStandaloneMusicLinks = computed(
  () =>
    mediaType.value === MediaTypes.MUSIC &&
    !displaySections.value.some((row) => row.is_enabled && row.section_type === 'hero_carousel'),
)

let layoutGeneration = 0

async function loadLayout(refresh = false, continuing = []) {
  const generation = ++layoutGeneration
  const current = () => generation === layoutGeneration
  loadingLayout.value = !layoutSections.value.length
  function applyLayout(layout) {
    if (!current()) return
    emptyReason.value = layout.only_metadata ? 'metadata' : layout.catalog_empty ? 'empty' : null
    layoutSections.value = (layout.sections || []).filter((row) => row.is_enabled)
    loadingLayout.value = false
  }
  try {
    await loadPageSections(applyLayout, mediaType.value, refresh, continuing)
  } catch (error) {
    if (!current() || continuing.length) return
    emptyReason.value = null
    if (error.response?.status === 404) {
      layoutSections.value = []
    } else {
      logger.error('Error loading page layout:', error)
      // Fallback: use default sections if API fails
      layoutSections.value = [
        {
          guid: 'fallback-hero',
          section_type: 'hero_carousel',
          order_index: 0,
          title: null,
          config: {},
          is_enabled: true,
        },
        {
          guid: 'fallback-cw',
          section_type: 'continue_watching',
          order_index: 1,
          title: null,
          config: {},
          is_enabled: true,
        },
        {
          guid: 'fallback-fav',
          section_type: 'favorites',
          order_index: 2,
          title: null,
          config: {},
          is_enabled: true,
        },
        {
          guid: 'fallback-latest',
          section_type: 'latest_items',
          order_index: 3,
          title: null,
          config: { max_items: 20 },
          is_enabled: true,
        },
        {
          guid: 'fallback-trailers',
          section_type: 'trailers',
          order_index: 4,
          title: null,
          config: { max_items: 20 },
          is_enabled: true,
        },
        {
          guid: 'fallback-genres',
          section_type: 'all_genres',
          order_index: 5,
          title: null,
          config: { max_items_per_genre: 10 },
          is_enabled: true,
        },
      ]
    }
  } finally {
    if (generation === layoutGeneration) loadingLayout.value = false
  }
}

// Initialize
onMounted(() => {
  if (!route.meta.localOnly) loadLayout()
})

// Watch for route changes
watch(
  [
    () => route.params.mediaType,
    () => authStore.user?.guid,
    () => authStore.isSuperuser,
    () => authStore.uiLanguage,
  ],
  () => {
    layoutGeneration++
    emptyReason.value = null
    layoutSections.value = []
    if (authStore.user && !route.meta.localOnly) loadLayout()
  },
)

onUnmounted(() => {
  layoutGeneration++
})
</script>

<style lang="scss" scoped>
.media-list-page {
  background: $dark;
  padding-bottom: 2rem;
}
</style>
