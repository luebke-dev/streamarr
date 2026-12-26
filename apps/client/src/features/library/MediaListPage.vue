<template>
  <q-page class="media-list-page">
    <LocalMediaSection v-if="route.meta.localOnly" />
    <!-- Loading layout -->
    <MediaLoadingState v-else-if="loadingLayout" />
    <template v-else-if="emptyReason && !editor.editMode.value">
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
      <template v-for="(section, idx) in displaySections" :key="section.guid">
        <!-- Add section button (before each section in edit mode) -->
        <AddSectionButton v-if="editor.editMode.value" :order-index="idx" />

        <!-- Section with optional edit overlay -->
        <SectionEditOverlay
          v-if="editor.editMode.value"
          :section="section"
          :index="idx"
          :is-first="idx === 0"
          :is-last="idx === displaySections.length - 1"
        >
          <SectionRenderer
            :section="section"
            :eager="idx < 2"
            :media-type="mediaType"
            :edit-mode="editor.editMode.value"
            @navigate-to-item="navigateToItem"
            @play-item="playItem"
          />
        </SectionEditOverlay>

        <SectionRenderer
          v-else
          :section="section"
          :eager="idx < 2"
          :media-type="mediaType"
          @navigate-to-item="navigateToItem"
          @play-item="playItem"
        />
      </template>

      <!-- Add section button at the end in edit mode -->
      <AddSectionButton v-if="editor.editMode.value" :order-index="displaySections.length" />
    </template>

    <!-- Admin empty state: no layout OR layout exists but has no sections.
         Branches on layoutExists to either create the layout row first or
         drop straight into edit mode with the "add section" dialog open. -->
    <div
      v-else-if="authStore.isSuperuser"
      class="flex flex-center q-pa-xl"
      style="min-height: 50vh"
    >
      <div class="text-center">
        <q-icon name="mdi-view-dashboard-outline" size="4em" color="grey-6" />
        <div class="text-h6 text-grey-5 q-mt-md">
          {{
            layoutExists
              ? $t('pageLayouts.emptyLayoutPrompt', 'This layout has no sections yet')
              : $t('pageLayouts.createLayoutPrompt')
          }}
        </div>
        <q-btn
          v-if="!layoutExists"
          color="primary"
          :label="$t('pageLayouts.createLayout')"
          icon="mdi-plus"
          class="q-mt-md"
          @click="createLayoutForPage"
          :loading="creatingLayout"
        />
        <q-btn
          v-else
          color="primary"
          :label="$t('pageLayouts.addSection', 'Add Section')"
          icon="mdi-plus"
          class="q-mt-md"
          @click="enterEditAndAddSection"
        />
      </div>
    </div>

    <!-- Fallback: non-admin, no layout / no sections -->
    <div v-else class="flex flex-center q-pa-xl">
      <div class="text-center text-grey-5">
        <q-icon name="mdi-view-dashboard-outline" size="4em" />
        <div class="q-mt-md">
          {{ $t('common.noLayoutConfigured', 'No page layout configured') }}
        </div>
      </div>
    </div>

    <!-- Section config dialog -->
    <SectionConfigDialog
      v-if="!route.meta.localOnly && editor.editMode.value"
      v-model="editor.showConfigDialog.value"
      :section="editor.editingSection.value"
      :media-type="mediaType"
      :sections="editor.allSections.value"
      :genre-options="editor.genreOptions.value"
      :list-options="editor.listOptions.value"
      :platform-options="editor.platformOptions.value"
      :saving="editor.savingSection.value"
      @save="editor.saveSection"
    />

    <!-- IGDB Search Dialog (Games only) -->
    <q-dialog v-if="isGames" v-model="showIgdbSearch" persistent>
      <q-card dark style="min-width: 600px">
        <q-card-section>
          <div class="text-h6">{{ $t('game.searchIGDB') }}</div>
        </q-card-section>

        <q-card-section class="q-pt-none">
          <q-input
            v-model="igdbSearchQuery"
            :label="$t('game.searchForGames')"
            outlined
            @keyup.enter="searchIgdb"
          />
        </q-card-section>

        <q-card-actions align="right">
          <q-btn flat :label="$t('common.cancel')" color="grey-7" v-close-popup />
          <q-btn
            :label="$t('common.search')"
            color="primary"
            @click="searchIgdb"
            :loading="searchingIgdb"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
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
import { useI18n } from 'vue-i18n'
import { searchGamesIgdb } from 'src/features/gaming/gameCatalog'
import MusicMixCards from 'src/features/music/MusicMixCards.vue'
import MusicLibraryLinks from 'src/features/library/sections/MusicLibraryLinks.vue'
import { invalidateApiCache } from 'src/shared/api/responseCache'
import { MediaTypes } from 'src/features/library/mediaApi'
import { useAuthStore } from 'src/shared/session/auth'
import { useLayoutEditor, provideLayoutEditor } from 'src/features/library/home/useLayoutEditor'
import { arrangeHome, loadPageSections } from 'src/features/library/home/homeSections'
import SectionRenderer from 'src/features/library/sections/SectionRenderer.vue'
import { useMediaRowActions } from 'src/features/library/home/useMediaSection'
import { logger } from 'src/shared/utils/logger'

const LibraryEmptyState = defineAsyncComponent(() => import('./LibraryEmptyState.vue'))
const LocalMediaSection = defineAsyncComponent(() => import('./sections/LocalMediaSection.vue'))
const SectionEditOverlay = defineAsyncComponent(() => import('./sections/SectionEditOverlay.vue'))
const AddSectionButton = defineAsyncComponent(() => import('./sections/AddSectionButton.vue'))
const SectionConfigDialog = defineAsyncComponent(() => import('./sections/SectionConfigDialog.vue'))

const route = useRoute()
const { navigateToItem, playItem } = useMediaRowActions()
useI18n()
const authStore = useAuthStore()
const editor = useLayoutEditor()
provideLayoutEditor(editor)
provide('reloadPosterRows', () => {
  if (!editor.editMode.value && !route.meta.localOnly) void loadLayout(true)
})

// Layout state
const loadingLayout = ref(false)
const emptyReason = ref(null)
const layoutSections = shallowRef([])
const homePrefs = ref({})
const { layoutExists } = editor
const isFallbackLayout = ref(false)
const creatingLayout = ref(false)

// Check if this is the home page
const isHomePage = computed(() => route.path === '/' || route.meta.isHome)

// Media type from route param (e.g. /movies → 'MOVIES')
const mediaType = computed(() => {
  if (isHomePage.value) return null
  const param = route.params.mediaType
  return param ? param.toUpperCase() : null
})

const isGames = computed(() => mediaType.value === MediaTypes.GAMES)

// Sections to display: edit mode shows all (from editor), normal mode shows enabled only
const orderedSections = computed(() => {
  if (editor.editMode.value) return editor.allSections.value
  if (isHomePage.value) {
    const visible = arrangeHome(layoutSections.value, homePrefs.value)
    return visible.length ? visible : layoutSections.value
  }
  if (mediaType.value === MediaTypes.MUSIC)
    return layoutSections.value.filter((row) => row.section_type !== 'trailers')
  return layoutSections.value
})
const displaySections = useContinueSelection(orderedSections, (ids) => {
  if (!editor.editMode.value && !route.meta.localOnly) void loadLayout(true, ids)
})
const launcherSection = computed(() =>
  isGames.value ? displaySections.value.find((row) => row.section_type === 'game_launchers') : null,
)
const showStandaloneMusicLinks = computed(
  () =>
    mediaType.value === MediaTypes.MUSIC &&
    !displaySections.value.some((row) => row.is_enabled && row.section_type === 'hero_carousel'),
)

// Games-specific state
const showIgdbSearch = ref(false)
const igdbSearchQuery = ref('')
const searchingIgdb = ref(false)
// Deferred layout refresh after an IGDB import; tracked so it can be cancelled
// on unmount / route change instead of writing state on a departed page.
let igdbRefreshTimer = null

let layoutGeneration = 0

async function loadLayout(refresh = false, continuing = []) {
  const generation = ++layoutGeneration
  const current = () => generation === layoutGeneration && !editor.editMode.value
  loadingLayout.value = !layoutSections.value.length
  editor.editMode.value = false
  function applyLayout(layout) {
    if (!current()) return
    layoutExists.value = true
    emptyReason.value = layout.only_metadata ? 'metadata' : layout.catalog_empty ? 'empty' : null
    const expectedSlug = mediaType.value ? mediaType.value.toLowerCase() : 'home'
    isFallbackLayout.value = !!mediaType.value && layout.slug !== expectedSlug
    const allSections = [...(layout.sections || [])].sort((a, b) => a.order_index - b.order_index)
    // Games on a new server may inherit the shared Home layout. Leave its
    // editor untouched and respect even a disabled row in a custom layout.
    if (
      isGames.value &&
      layout.slug === 'home' &&
      !allSections.some((row) => row.section_type === 'game_launchers')
    ) {
      const index = allSections.findIndex(
        (s) => !['hero_carousel', 'continue_watching', 'latest_items'].includes(s.section_type),
      )
      allSections.splice(index < 0 ? allSections.length : index, 0, {
        guid: 'games-default-launchers',
        section_type: 'game_launchers',
        is_enabled: true,
        order_index: 0,
      })
    }
    layoutSections.value = allSections.filter((s) => s.is_enabled)
    if (!isFallbackLayout.value) editor.init(layout.guid, allSections)
    loadingLayout.value = false
  }
  try {
    await loadPageSections(
      authStore.isSuperuser,
      applyLayout,
      (prefs) => {
        if (current()) homePrefs.value = prefs
      },
      mediaType.value,
      refresh,
      continuing,
    )
  } catch (error) {
    if (!current() || continuing.length) return
    emptyReason.value = null
    if (error.response?.status === 404) {
      layoutExists.value = false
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
      layoutExists.value = true
    }
  } finally {
    if (generation === layoutGeneration) loadingLayout.value = false
  }
}

// Create layout for this page
async function createLayoutForPage() {
  creatingLayout.value = true
  try {
    const slug = mediaType.value ? mediaType.value.toLowerCase() : 'home'
    const name = mediaType.value
      ? mediaType.value.charAt(0) + mediaType.value.slice(1).toLowerCase()
      : 'Home'
    await editor.createLayout(name, slug)
    layoutExists.value = true
  } catch (error) {
    // 409 = layout already exists for this slug; don't crash, just enter
    // edit mode on the existing one. Backend now returns the existing
    // layout's guid in the error detail so the editor can take it from there.
    const existingGuid = error?.response?.data?.detail?.existing_layout_guid
    if (error?.response?.status === 409 && existingGuid) {
      logger.info('Layout already exists; switching into edit mode')
      editor.init(existingGuid, [])
      editor.editMode.value = true
      layoutExists.value = true
    } else {
      logger.error('Error creating layout:', error)
    }
  } finally {
    creatingLayout.value = false
  }
}

// Drop into edit mode and immediately open the "add section" dialog so the
// admin doesn't have to hunt for the right button on an empty layout.
function enterEditAndAddSection() {
  editor.editMode.value = true
  editor.openAddDialog(0)
}

// When edit mode is activated on a fallback layout, create a page-specific layout first
watch(
  () => editor.editMode.value,
  async (active) => {
    if (!active && layoutExists.value && !route.meta.localOnly) {
      await loadLayout(true)
      return
    }
    if (active) {
      layoutGeneration++
      invalidateApiCache('/api/page-layouts/')
      loadingLayout.value = false
      // Only edit section definitions. A changed filter must not reuse rendered results.
      editor.allSections.value = editor.allSections.value.map((section) =>
        Object.fromEntries(Object.entries(section).filter(([key]) => !key.startsWith('rendered_'))),
      )
    }
    if (active && isFallbackLayout.value) {
      const slug = mediaType.value ? mediaType.value.toLowerCase() : 'home'
      const name = mediaType.value
        ? mediaType.value.charAt(0) + mediaType.value.slice(1).toLowerCase()
        : 'Home'
      await editor.createLayout(name, slug)
      isFallbackLayout.value = false
      layoutExists.value = true
    }
  },
)

// IGDB Search
async function searchIgdb() {
  if (!igdbSearchQuery.value.trim()) return
  searchingIgdb.value = true
  try {
    await searchGamesIgdb(igdbSearchQuery.value)
    showIgdbSearch.value = false
    igdbSearchQuery.value = ''
    if (igdbRefreshTimer) clearTimeout(igdbRefreshTimer)
    igdbRefreshTimer = setTimeout(() => {
      igdbRefreshTimer = null
      loadLayout(true)
    }, 2000)
  } catch (error) {
    logger.error('Error searching IGDB:', error)
  } finally {
    searchingIgdb.value = false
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
    if (igdbRefreshTimer) {
      clearTimeout(igdbRefreshTimer)
      igdbRefreshTimer = null
    }
    layoutGeneration++
    layoutExists.value = false
    emptyReason.value = null
    editor.editMode.value = false
    editor.showConfigDialog.value = false
    isFallbackLayout.value = false
    layoutSections.value = []
    homePrefs.value = {}
    if (authStore.user && !route.meta.localOnly) loadLayout()
  },
)

onUnmounted(() => {
  layoutGeneration++
  if (igdbRefreshTimer) {
    clearTimeout(igdbRefreshTimer)
    igdbRefreshTimer = null
  }
})
</script>

<style lang="scss" scoped>
.media-list-page {
  background: $dark;
  padding-bottom: 2rem;
}
</style>
