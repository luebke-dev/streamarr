<template>
  <div class="media-list-page">
    <LocalMediaSection v-if="route.meta.localOnly" />
    <!-- Loading layout -->
    <div v-else-if="loadingLayout" class="flex flex-center q-pa-xl" style="min-height: 50vh">
      <q-spinner-dots size="50px" color="primary" />
    </div>

    <!-- Render sections from layout config -->
    <template v-else-if="displaySections.length > 0">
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
            :media-type="mediaType"
            :edit-mode="editor.editMode.value"
            @navigate-to-item="navigateToItem"
            @play-item="playItem"
          />
        </SectionEditOverlay>

        <SectionRenderer
          v-else
          :section="section"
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
    <div v-else-if="authStore.isAdmin" class="flex flex-center q-pa-xl" style="min-height: 50vh">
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
      v-if="!route.meta.localOnly"
      v-model="editor.showConfigDialog.value"
      :section="editor.editingSection.value"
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
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch, provide } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import {
  getShowResume,
  fetchPageLayoutViaApi,
  searchGamesIgdb,
} from 'src/services/userMediaService'
import { cachedApiGet, invalidateApiCache } from 'src/composables/useApiResponseCache'
import { MediaTypes, getMediaItemChildren } from 'src/composables/useUnifiedMedia'
import { useAuthStore } from 'src/stores/auth'
import {
  useLayoutEditor,
  provideLayoutEditor,
  layoutExists as sharedLayoutExists,
} from 'src/composables/useLayoutEditor'
import { arrangeHome, loadHome } from 'src/services/homeSections'
import LocalMediaSection from 'src/components/sections/LocalMediaSection.vue'
import SectionRenderer from 'src/components/sections/SectionRenderer.vue'
import SectionEditOverlay from 'src/components/sections/SectionEditOverlay.vue'
import AddSectionButton from 'src/components/sections/AddSectionButton.vue'
import SectionConfigDialog from 'src/components/sections/SectionConfigDialog.vue'
import { getItemType } from 'src/composables/useMediaFormatters'
import { logger } from 'src/utils/logger'

const route = useRoute()
const router = useRouter()
useI18n()
const authStore = useAuthStore()
const editor = useLayoutEditor()
provideLayoutEditor(editor)
provide('reloadPosterRows', () => {
  if (!editor.editMode.value && !route.meta.localOnly) void loadLayout()
})

// Layout state
const loadingLayout = ref(false)
const layoutSections = ref([])
const homePrefs = ref({})
const layoutExists = sharedLayoutExists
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
const displaySections = computed(() => {
  if (editor.editMode.value) return editor.allSections.value
  if (isHomePage.value) {
    const visible = arrangeHome(layoutSections.value, homePrefs.value)
    return visible.length ? visible : layoutSections.value
  }
  return layoutSections.value
})

// Games-specific state
const showIgdbSearch = ref(false)
const igdbSearchQuery = ref('')
const searchingIgdb = ref(false)
// Deferred layout refresh after an IGDB import; tracked so it can be cancelled
// on unmount / route change instead of writing state on a departed page.
let igdbRefreshTimer = null

// Navigate to item detail page
function navigateToItem(guidOrItem) {
  const guid =
    typeof guidOrItem === 'string'
      ? guidOrItem
      : guidOrItem.guid || (guidOrItem.in_library && guidOrItem.id)
  if (!guid) return
  router.push(`/media/${guid}`)
}

// Play item
async function playItem(item) {
  if (!item || !item.guid) return

  if (/^episodes?$/i.test(item.media_type || item.type)) {
    router.push('/play/' + item.guid + '?type=episode')
    return
  }
  const type = getItemType(item)

  if (type === 'show') {
    try {
      const resumeData = await getShowResume(item.guid)
      if (resumeData?.episode?.guid) {
        router.push(`/play/${resumeData.episode.guid}?type=episode`)
        return
      }
    } catch {
      // fallback below
    }

    try {
      const seasons = (await getMediaItemChildren(item.guid, true)) || []
      if (seasons.length === 0) {
        return
      }
      const firstSeason = seasons.find((s) => s.sequence_number === 1) || seasons[0]
      const episodes = (await getMediaItemChildren(firstSeason.guid, true)) || []
      if (episodes.length === 0) {
        return
      }
      const firstEpisode = episodes.find((e) => e.sequence_number === 1) || episodes[0]
      router.push(`/play/${firstEpisode.guid}?type=episode`)
    } catch (err) {
      logger.error('Error starting show playback:', err)
    }
    return
  }

  const playType = type === 'game' ? 'game' : 'movie'
  router.push(`/play/${item.guid}?type=${playType}`)
}

let layoutGeneration = 0

async function loadLayout() {
  const generation = ++layoutGeneration
  const current = () => generation === layoutGeneration && !editor.editMode.value
  loadingLayout.value = !layoutSections.value.length
  editor.editMode.value = false
  function applyLayout(layout) {
    if (!current()) return
    layoutExists.value = true
    const expectedSlug = mediaType.value ? mediaType.value.toLowerCase() : 'home'
    isFallbackLayout.value = !!mediaType.value && layout.slug !== expectedSlug
    const allSections = [...(layout.sections || [])].sort((a, b) => a.order_index - b.order_index)
    layoutSections.value = allSections.filter((s) => s.is_enabled)
    if (!isFallbackLayout.value) editor.init(layout.guid, allSections)
    loadingLayout.value = false
  }
  try {
    if (!mediaType.value) {
      await loadHome(authStore.isAdmin, applyLayout, (prefs) => {
        if (current()) homePrefs.value = prefs
      })
    } else {
      const fetchLayout = authStore.isAdmin ? fetchPageLayoutViaApi : cachedApiGet
      const suffix = authStore.isAdmin ? '' : '/rendered'
      const response = await fetchLayout(
        `/api/page-layouts/media-type/${mediaType.value.toLowerCase()}${suffix}`,
        {},
        { ttlMs: 5 * 60_000, staleTtlMs: 30 * 60_000 },
      )
      applyLayout(response.data)
    }
  } catch (error) {
    if (!current()) return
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

// Sync editor changes back to the normal display sections
watch(
  () => editor.allSections.value,
  (sections) => {
    layoutSections.value = sections.filter((s) => s.is_enabled)
  },
  { deep: true },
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
      loadLayout()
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
  [() => route.params.mediaType, () => authStore.user?.guid, () => authStore.isAdmin, () => authStore.uiLanguage],
  () => {
    if (igdbRefreshTimer) {
      clearTimeout(igdbRefreshTimer)
      igdbRefreshTimer = null
    }
    layoutGeneration++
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
  min-height: 100vh;
  background: $dark;
  padding-bottom: 2rem;
}
</style>
