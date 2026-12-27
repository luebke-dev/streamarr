<template>
  <q-page class="search-results-page q-py-md">
    <div class="search-results-container">
      <header class="search-header">
        <div class="search-header__title">
          <q-icon name="mdi-magnify" size="1.5rem" color="primary" />
          <h1 class="text-h6 text-weight-bold q-ma-none ellipsis">
            {{ resultsHeading }}
          </h1>
          <span v-if="hasSearchContext" class="search-header__count ellipsis" role="status">
            <template v-if="loading || loadingCatalog">
              <q-spinner size="14px" class="q-mr-xs" />
              {{ loading ? $t('common.loading') : $t('searchResultsPage.loadingCatalog') }}
            </template>
            <template v-else>{{ resultSummary }}</template>
          </span>
        </div>

        <div class="row no-wrap items-center q-gutter-x-xs">
          <q-btn
            v-if="activeFilterCount"
            flat dense round
            icon="mdi-filter-remove"
            :aria-label="$t('searchResultsPage.clearAll')"
            @click="clearAllFilters"
          >
            <q-tooltip>{{ $t('searchResultsPage.clearAll') }}</q-tooltip>
          </q-btn>
          <q-btn
            rounded
            no-wrap
            outline
            no-caps
            icon="mdi-tune-variant"
            :label="$t('searchResultsPage.filters')"
            :color="filtersOpen ? 'primary' : undefined"
            :aria-expanded="filtersOpen"
            @click="filtersOpen = !filtersOpen"
          >
            <q-badge v-if="activeFilterCount" floating color="primary">
              {{ activeFilterCount }}
            </q-badge>
          </q-btn>
        </div>
      </header>

      <SearchFilterBar
        v-if="filtersOpen || activeFilterCount"
        v-bind="options"
        v-model="filters"
        :expanded="filtersOpen"
        class="q-mb-md"
        @genre-filter="filterGenreOptions"
        @person-filter="filterPersonOptions"
        @studio-filter="filterStudioOptions"
      />

      <main class="search-content">
        <div v-if="!hasSearchContext" class="search-state">
          <q-icon name="mdi-text-search" size="4em" color="grey-5" />
          <h2>{{ $t('searchResultsPage.newSearch') }}</h2>
        </div>

        <template v-else>
          <div v-if="typeTabs.length || loading || loadingCatalog || searchResults.length" class="results-toolbar">
            <q-tabs
              :model-value="activeTab"
              dense
              no-caps
              inline-label
              active-color="primary"
              indicator-color="primary"
              class="results-tabs"
              @update:model-value="selectTab"
            >
              <q-tab name="all" :label="$t('searchResultsPage.tabAll')">
                <q-badge v-if="allCount" class="q-ml-sm" color="grey-7" :label="allCount" />
              </q-tab>
              <q-tab v-for="tab in typeTabs" :key="tab.type" :name="tab.type" :icon="tab.icon">
                <span class="q-ml-xs">{{ tab.label }}</span>
                <q-icon
                  v-if="tab.warning"
                  name="mdi-cloud-alert-outline"
                  size="16px"
                  color="amber-5"
                  class="q-ml-xs"
                  role="img"
                  :aria-label="tab.warning"
                >
                  <q-tooltip>{{ tab.warning }}</q-tooltip>
                </q-icon>
                <q-badge
                  v-if="tab.count"
                  class="q-ml-sm"
                  :style="libraryBadgeStyle(tab.type)"
                  :label="tab.count"
                />
              </q-tab>
            </q-tabs>

            <q-select
              v-model="sortValue"
              :options="sortOptions"
              :label="$t('searchResultsPage.sortBy')"
              emit-value
              map-options
              dense
              outlined
              options-dense
              class="results-sort"
            />
          </div>

          <q-banner
            v-if="catalogNotice && !loading && !loadingCatalog"
            rounded
            :inline-actions="$q.screen.gt.xs"
            class="bg-transparent q-mb-sm text-grey-4"
            role="status"
          >
            <template #avatar>
              <q-icon name="mdi-cloud-alert-outline" color="amber-5" />
            </template>
            {{ catalogNotice }}
            <template #action>
              <q-btn flat no-caps color="primary" :label="$t('searchResultsPage.retrySearch')" @click="retrySearch" />
            </template>
          </q-banner>

          <section v-if="people.length" class="q-mb-lg">
            <h2 class="text-subtitle1 q-my-sm">{{ t('searchResultsPage.people') }}</h2>
            <div class="row no-wrap q-gutter-sm scroll q-pb-sm">
              <q-btn v-for="person in people" :key="person.guid" rounded no-caps
                class="col-auto" color="grey-9" :to="'/person/' + person.guid"
                :data-couch-item="'person-' + person.guid">
                <q-avatar size="34px" class="q-mr-sm">
                  <ArtworkImage v-if="person.profile_path" :src="getTmdbImageUrl(person.profile_path, 'w185')" fit="cover" />
                  <q-icon v-else name="mdi-account" />
                </q-avatar>
                {{ person.name }}
              </q-btn>
            </div>
          </section>

          <!-- Skeletons keep the grid in place instead of collapsing to a spinner. -->
          <div v-if="loading" class="results-grid">
            <div v-for="n in 12" :key="n" class="skeleton-card">
              <q-skeleton square class="skeleton-card__poster" />
              <q-skeleton type="text" width="80%" />
              <q-skeleton type="text" width="50%" />
            </div>
          </div>

          <div v-else-if="hasNoResults" class="search-state">
            <q-icon name="mdi-magnify-close" size="4em" color="grey-5" />
            <h2>{{ $t('searchResultsPage.noResults') }}</h2>
            <p class="text-body1 text-grey-6">{{ $t('searchResultsPage.noResultsHint') }}</p>
            <q-btn
              v-if="!activeFilterCount"
              color="primary"
              icon="mdi-home"
              :label="$t('searchResultsPage.backToHome')"
              class="q-mt-md"
              @click="$router.push('/')"
            />
          </div>

          <template v-else>
            <aside v-if="navigating && preview" class="search-preview">
              <PosterFrame
                v-if="getPosterUrl(preview)"
                :media="preview"
                class="preview-art overflow-hidden"
                actions-disabled
                flat
              >
                <ArtworkImage :src="getPosterUrl(preview)" :alt="preview.title" class="full-height full-width" />
              </PosterFrame>
              <div class="col">
                <h2 class="ellipsis">{{ preview.title }}</h2>
                <span class="text-grey-4">{{ getSubtitle(preview) }}</span>
                <p>{{ preview.description || preview.overview || preview.tagline }}</p>
              </div>
            </aside>
            <SearchGrid
              class="results-grid"
              :items="searchResults"
              :card-type="getCardType"
              v-slot="{ item, index: idx }"
            >
              <div :key="resultKey(item, idx)" class="search-item">
                <PosterCard
                  :media="item"
                  :type="getCardType(item)"
                  :title="item.title"
                  :image-url="getPosterUrl(item)"
                  :rating="item.rating"
                  :couch-id="String(resultKey(item, idx))"
                  @focusin="selected = item"
                  @mouseenter="selected = item"
                  :aria-busy="openingResult === item"
                  @click="navigateToResult(item)"
                />
                <div v-if="openingResult === item" class="opening-result" role="status">
                  <q-spinner size="24px" />
                  <span class="q-sr-only">{{ $t('common.loading') }}</span>
                </div>
                <PosterCaption :item="item" :subtitle="getSubtitle(item)" />
              </div>
            </SearchGrid>

            <!-- The button auto-loads the next page once it scrolls into view, and
                 stays clickable for keyboard and screen-reader users. (QIntersection
                 is the wrong tool here: it only *renders* its content once visible,
                 so its zero-height placeholder never reliably triggers.) -->
            <div v-if="hasMore" v-intersection="onSentinel" class="results-more">
              <q-btn
                flat
                no-caps
                color="primary"
                :loading="loadingMore"
                :label="$t('searchResultsPage.loadMore')"
                @click="loadMore"
              />
            </div>

            <section v-if="listResults.length" class="lists-section">
              <div class="lists-section__header">
                <q-icon name="mdi-format-list-bulleted" color="teal" size="1.3rem" />
                <span>{{ $t('searchResultsPage.sectionLists') }}</span>
                <q-badge color="teal" :label="listResults.length" />
              </div>
              <div class="results-grid">
                <ListResultCard
                  v-for="list in listResults"
                  :key="list.guid"
                  :list="list"
                  @click="$router.push(`/lists/${list.guid}`)"
                />
              </div>
            </section>
          </template>
        </template>
      </main>
    </div>
  </q-page>
</template>

<script>
// Only the last search, in memory for the lifetime of its signed-in account.
const searches = new WeakMap()
</script>
<script setup>
import { usePersonResults } from 'src/features/library/people/usePersonResults'
import { getTmdbImageUrl, libraryForType } from 'src/shared/composables/useMediaFormatters'
import { libraryBadgeStyle } from 'src/shared/utils/libraryColors'
import SearchGrid from 'src/features/search/SearchGrid.vue'
import PosterCaption from 'src/features/library/artwork/PosterCaption.vue'
import { useAuthStore } from 'src/shared/session/auth'
import { useCouchMode } from 'src/shared/navigation/useCouchMode'
import { MOBILE_SCROLL_TARGET } from 'src/shared/navigation/mobileNav'

import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { computed, defineAsyncComponent, ref, shallowRef, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter, onBeforeRouteLeave } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useSearchFilterOptions } from './useSearchFilterOptions'
import PosterFrame from 'src/features/library/artwork/PosterFrame.vue'
import PosterCard from 'src/features/library/artwork/PosterCard.vue'
import ListResultCard from 'src/features/library/lists/ListResultCard.vue'
import { useMediaTypeMapping } from 'src/features/library/useMediaTypeMapping'
import { useSearchFilters } from 'src/features/search/useSearchFilters'
import { useSearchAPI } from 'src/features/search/useSearchAPI'
import {
  buildSectionConfig,
  buildSortOptions,
  SECTION_ORDER,
  TYPE_TO_MEDIA_TYPE,
  FILTER_ONLY_KEYS,
  PANEL_FILTER_KEYS,
  isEmptyFilterValue,
} from 'src/features/search/searchOptions'

const { navigating } = useCouchMode()
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { getCardType, getPosterUrl, getResultKey, getSubtitle } = useMediaTypeMapping()

const SearchFilterBar = defineAsyncComponent(() => import('./SearchFilterBar.vue'))
const filtersOpen = ref(false)

// Filter state synced with URL query.
const {
  searchQuery: urlSearchQuery,
  filters,
  isBrowseMode,
  onQueryChange,
} = useSearchFilters(route, router)

const { options, filterGenreOptions, filterPersonOptions, filterStudioOptions } =
  useSearchFilterOptions(filtersOpen, filters)
const {
  snapshot,
  resume,
  searchResults,
  listResults,
  totalResults,
  typeCounts,
  loading,
  loadingMore,
  hasMore,
  performSearch,
  incompleteTypes,
  loadingCatalog,
  cancelSearch,
  retrySearch,
  loadMore,
  openingResult,
  navigateToResult,
} = useSearchAPI(router)

const account = useAuthStore().user
const previous = searches.get(account)
searches.delete(account)
let restore =
  previous &&
  previous.path === route.fullPath &&
  previous.position === window.history.state?.position
    ? previous
    : null
onBeforeRouteLeave(() => {
  if (account && !loading.value && !loadingCatalog.value && searchResults.value.length) {
    searches.set(account, {
      path: route.fullPath,
      position: window.history.state?.position,
      data: snapshot(),
      filtersOpen: filtersOpen.value,
      scrollTop: document.querySelector(MOBILE_SCROLL_TARGET)?.scrollTop,
      focus:
        document.activeElement?.dataset.couchItem ||
        document.querySelector('.search-item [data-tv-focus]')?.dataset.couchItem,
    })
  }
})
let frame
onMounted(() => {
  const id = restore?.focus
  const top = restore?.scrollTop
  if (id || top)
    frame = requestAnimationFrame(() => {
      if (top) document.querySelector(MOBILE_SCROLL_TARGET)?.scrollTo(0, top)
      if (!id) return
      frame = requestAnimationFrame(() => {
        document
          .querySelector('.search-item [data-couch-item="' + CSS.escape(id) + '"]')
          ?.focus({ preventScroll: true })
      })
    })
})
onBeforeUnmount(() => cancelAnimationFrame(frame))
onQueryChange((q, activeFilters) => {
  if (restore && route.fullPath === restore.path) {
    filtersOpen.value = restore.filtersOpen
    resume(restore.data, q || null, activeFilters)
    return
  }
  restore = null
  if (q || Object.keys(activeFilters).length > 0) {
    performSearch(q || null, activeFilters)
  } else cancelSearch()
})

const searchQuery = computed(() => urlSearchQuery.value)

const activeFilterCount = computed(
  () => PANEL_FILTER_KEYS.filter((key) => !isEmptyFilterValue(filters.value[key])).length,
)

const hasSearchContext = computed(() => Boolean(searchQuery.value || isBrowseMode.value))
const people = usePersonResults(searchQuery, computed(() => !!filters.value.media_type || activeFilterCount.value > 0))
const hasNoResults = computed(
  () =>
    !loadingCatalog.value &&
    !incompleteTypes.value.length &&
    hasSearchContext.value &&
    !searchResults.value.length &&
    !listResults.value.length &&
    !people.value.length,
)
const resultSummary = computed(() =>
  t('searchResultsPage.resultsFound', { count: totalResults.value + people.value.length }),
)
const resultsHeading = computed(() =>
  searchQuery.value ? searchQuery.value : t('searchResultsPage.searchResults'),
)

const selected = shallowRef(null)
const preview = computed(() =>
  searchResults.value.includes(selected.value) ? selected.value : searchResults.value[0],
)

function resultKey(item, idx) {
  return item.guid ?? [item.type, getResultKey(item), idx].join(':')
}

// --- Type tabs -------------------------------------------------------------
// Counts come from the API's facets, which are counted across *all* types
// regardless of the active one — so switching tabs never blanks the others.
const sectionConfig = buildSectionConfig(t)

const typeTabs = computed(() =>
  SECTION_ORDER.filter((type) => typeCounts.value[type] || incompleteTypes.value.includes(type)).map((type) => {
    const cfg = sectionConfig[type] || {}
    return {
      type,
      icon: cfg.icon,
      label: cfg.label ?? type,
      count: typeCounts.value[type],
      warning: incompleteTypes.value.includes(type) ? sourceWarning(type) : null,
    }
  }),
)

const allCount = computed(() =>
  Object.values(typeCounts.value).reduce((sum, count) => sum + count, 0),
)

const activeTab = computed(() => {
  const mediaType = filters.value.media_type
  if (!mediaType) return 'all'
  if (libraryForType(mediaType) === 'MUSIC') return 'music'
  const match = Object.entries(TYPE_TO_MEDIA_TYPE).find(([, value]) => value === mediaType)
  return match ? match[0] : 'all'
})

function sourceWarning(type) {
  return t('searchResultsPage.unavailable.' + type)
}

// Partial results still belong on the page. Mark missing categories on their
// tabs, reserving the full explanation for an affected tab or an empty result.
const catalogNotice = computed(() => {
  const missing = incompleteTypes.value
  if (missing.includes('unknown')) return sourceWarning('unknown')
  if (activeTab.value !== 'all') {
    return missing.includes(activeTab.value) ? sourceWarning(activeTab.value) : ''
  }
  if (searchResults.value.length || listResults.value.length || people.value.length) return ''
  return missing.map(sourceWarning).join(' ')
})

function selectTab(tab) {
  filters.value = {
    ...filters.value,
    media_type: tab === 'all' ? null : TYPE_TO_MEDIA_TYPE[tab],
  }
}

// --- Sorting ---------------------------------------------------------------
// Text within a filtered row still searches the library. Provider hits have no date added.
const sortOptions = computed(() => {
  const options = buildSortOptions(t)
  if (!searchQuery.value || activeFilterCount.value) return options
  return options.filter((option) => !option.value.startsWith('created_at'))
})

const sortValue = computed({
  get: () => `${filters.value.sort_by || '_score'}:${filters.value.sort_order || 'desc'}`,
  set: (value) => {
    const [sortBy, sortOrder] = value.split(':')
    filters.value = { ...filters.value, sort_by: sortBy, sort_order: sortOrder }
  },
})

function clearAllFilters() {
  const cleared = { ...filters.value }
  for (const key of FILTER_ONLY_KEYS) cleared[key] = null
  filters.value = cleared
}

function onSentinel(entry) {
  if (entry.isIntersecting) loadMore()
}
</script>

<style lang="scss" scoped>
.search-results-page {
  overflow-anchor: none;
  min-height: 100%;
}

.search-results-container {
  max-width: var(--library-width);
  padding: 0 var(--library-gutter);
  margin: 0 auto;
}

.search-item {
  position: relative;
  min-width: 0;
}
.opening-result {
  position: absolute;
  top: 8px;
  inset-inline-end: 8px;
  display: grid;
  padding: 6px;
  color: white;
  background: rgb(0 0 0 / 75%);
  border-radius: 50%;
  pointer-events: none;
}
.search-preview {
  display: flex;
  align-items: center;
  gap: 20px;
  margin-bottom: 20px;
  min-height: 148px;
  padding: 12px 20px;
  background: linear-gradient(100deg, #1d232c, #111 75%);
  border-radius: 12px;
  .preview-art {
    width: 80px;
    height: 120px;
    border-radius: 6px;
  }
  .col {
    min-width: 0;
  }
  h2 {
    font-size: clamp(1.25rem, 1.65vw, 2rem);
    font-weight: 600;
    line-height: 1.3;
    margin: 0;
  }
  p {
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    max-width: 86ch;
    margin: 6px 0 0;
    line-height: 1.45;
  }
}
@media (max-width: 700px) {
  .search-preview {
    display: none;
  }
}
.search-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 12px;
}

.search-header__title {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 0 10px;
  min-width: 0;
}

.search-header__count {
  grid-column: 2;
  flex-shrink: 0;
  font-size: 0.85rem;
  opacity: 0.65;
}

.results-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.2);
}

.results-tabs {
  min-width: 0;
  flex: 1;
}

.results-sort {
  width: 200px;
  flex-shrink: 0;
  padding-bottom: 6px;
}

.skeleton-card__poster {
  width: 100%;
  aspect-ratio: 2 / 3;
  margin-bottom: 8px;
}

.results-more {
  display: flex;
  justify-content: center;
  padding: 24px 0;
}

.lists-section {
  margin-top: 32px;
  padding-top: 20px;
  border-top: 1px solid rgba(128, 128, 128, 0.2);
}

.lists-section__header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
  font-size: 1.05rem;
  font-weight: 700;
}

.search-state {
  display: flex;
  min-height: 360px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 32px 16px;

  h2 {
    margin: 16px 0 8px;
    font-size: 1.35rem;
    font-weight: 700;
  }
}

@media (max-width: 768px) {
  .results-toolbar {
    align-items: stretch;
    flex-direction: column;
    gap: 8px;
  }

  .results-sort {
    width: 100%;
  }
}

@media (max-width: 480px) {
  .search-results-page {
    padding: 12px;
  }
}
</style>
