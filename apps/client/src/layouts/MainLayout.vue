<template>
  <q-layout
    view="lHh Lpr lFf"
    :container="mobileBrowser"
    :style="mobileHeight ? { height: mobileHeight } : undefined"
    class="main-shell"
    data-tv-shell
    :data-tv-libraries="canBrowse || undefined"
  >
    <q-header class="bg-dark">
      <q-toolbar class="stream-toolbar">
        <template v-if="!searchMode">
          <PageToolbarTitle
            :title="route.meta.isHome && !isMobile ? settingsStore.getSiteName : t(pageTitle)"
            :home-label="settingsStore.getSiteName || t('home')"
            :heading="!route.meta.contentHeading"
            :class="{ 'with-nav': !isMobile }"
          />
          <nav v-if="!isMobile" class="library-nav" :aria-label="t('drawer.libraries')">
            <router-link to="/" @pointerenter="prepareLibrary()" @focus="prepareLibrary()">
              {{ t('home') }}
            </router-link>
            <router-link
              v-for="entry in linksList"
              :key="entry.link"
              :to="entry.link"
              @pointerenter="prepareLibrary(entry.type)"
              @focus="prepareLibrary(entry.type)"
            >
              {{ entry.title }}
            </router-link>
            <button
              v-if="authStore.isLoggedIn"
              type="button"
              class="lists-link"
              aria-haspopup="dialog"
              @click="librarySheetOpen = true"
            >
              {{ t('drawer.myLists') }}
            </button>
          </nav>
          <q-btn
            v-if="
              authStore.isSuperuser && layoutEditor?.layoutExists.value && !route.meta.localOnly
            "
            flat
            dense
            round
            :icon="layoutEditMode ? 'mdi-pencil-off' : 'mdi-pencil'"
            :color="layoutEditMode ? 'positive' : undefined"
            :aria-label="layoutEditLabel"
            @click="layoutEditor.toggleEditMode()"
          >
            <q-tooltip>{{ layoutEditLabel }}</q-tooltip>
          </q-btn>
          <PartyButton :games="linksList.some((item) => item.link === '/games')" />
          <CouchModeButton />
          <RemoteControlButton />

          <NotificationCenter v-if="!nativeApp" />
          <AccountButton />

          <q-btn
            v-if="!isMobile"
            flat
            dense
            round
            icon="mdi-magnify"
            :aria-label="$t('moviesPage.search')"
            @click="openLayoutSearch"
          />
        </template>

        <!-- Search mode: Show search input -->
        <template v-else>
          <q-input
            ref="searchInputRef"
            :model-value="searchQuery"
            autocomplete="off"
            enterkeyhint="search"
            class="full-width-search q-ml-sm"
            :placeholder="$t('indexPage.searchPlaceholder')"
            dense
            standout
            borderless
            dark
            @update:model-value="updateSearch"
            @keyup.enter="submitSearch"
            @keyup.escape="closeSearch"
          >
            <template v-slot:prepend>
              <q-icon name="mdi-magnify" color="white" />
            </template>
            <template v-slot:append>
              <q-btn
                v-if="searchQuery"
                flat
                round
                dense
                icon="mdi-delete"
                color="white"
                :aria-label="$t('indexPage.clearSearch')"
                @click="updateSearch('')"
              />
              <q-btn
                flat
                round
                dense
                icon="mdi-close"
                color="white"
                :aria-label="$t('indexPage.closeSearch')"
                @click="closeSearch"
              />
            </template>
          </q-input>
        </template>
      </q-toolbar>
      <CouchSelectionBar v-if="route.name !== 'play'" />
    </q-header>

    <q-page-container class="main-pages">
      <!-- Global Banners -->
      <GlobalBanners />
      <FriendRequestBanner v-if="settingsStore.isFriendsEnabled && route.path !== '/friends'" />

      <router-view v-if="playerRoute" :route="playerRoute" v-slot="{ Component }">
        <component
          :is="Component"
          :playback-route="playerRoute"
          :mini="mini"
          @minimize="minimize"
          @expand="router.push(playerRoute.fullPath)"
          @dismiss="pinned = null"
          @advance="pinned = router.resolve($event)"
        />
      </router-view>
      <router-view v-if="route.name !== 'play'" />
    </q-page-container>

    <!-- Quasar reserves the measured height of the whole stack, including the safe area. -->
    <q-footer v-if="isMobile || showPlayer" class="app-footer bg-dark">
      <AudioPlayer v-if="showPlayer" />
      <nav v-if="isMobile" class="mobile-nav__bar" :aria-label="$t('mobileNav.label')">
        <button
          v-for="tab in mobileTabs"
          :key="tab.key"
          type="button"
          class="mobile-nav__item"
          :class="{ 'mobile-nav__item--active': tab.active }"
          :aria-current="tab.active ? 'page' : undefined"
          @click="tab.action"
        >
          <q-icon :name="tab.active ? tab.iconActive : tab.icon" size="24px" />
          <span class="mobile-nav__label">{{ tab.label }}</span>
        </button>
      </nav>
    </q-footer>

    <q-dialog v-model="librarySheetOpen" :position="isMobile ? 'bottom' : 'standard'">
      <q-card class="bg-dark text-white" :class="isMobile ? 'mobile-sheet' : 'lists-dialog'">
        <q-card-section class="row items-center q-pb-none">
          <div class="text-subtitle1">
            {{ t(isMobile ? 'mobileNav.library' : 'drawer.myLists') }}
          </div>
          <q-space />
          <q-btn
            v-if="!isMobile && authStore.isLoggedIn"
            flat
            dense
            round
            icon="mdi-plus"
            :aria-label="t('drawer.createNewList')"
            @click="createNewList"
          >
            <q-tooltip v-if="!couch.navigating.value">{{ t('drawer.createNewList') }}</q-tooltip>
          </q-btn>
          <q-btn flat dense round icon="mdi-close" :aria-label="$t('common.close')" v-close-popup />
        </q-card-section>
        <q-list v-if="isMobile" dense>
          <q-item-label header>{{ $t('drawer.libraries') }}</q-item-label>
          <DrawerItem
            v-for="(entry, index) in linksList"
            :key="entry.link"
            :title="entry.title"
            :link="entry.link"
            :icon="entry.icon"
            :data-tv-default="index === 0 ? '' : undefined"
            @pointerdown="prepareLibrary(entry.type)"
            @focus="prepareLibrary(entry.type)"
          />
        </q-list>
        <q-list v-if="authStore.isLoggedIn" separator dense>
          <q-item-label v-if="isMobile" header class="row items-center justify-between">
            {{ $t('drawer.myLists') }}
            <q-btn
              flat
              dense
              round
              size="sm"
              icon="mdi-plus"
              :aria-label="t('drawer.createNewList')"
              @click="createNewList"
            >
              <q-tooltip v-if="!couch.navigating.value">{{ $t('drawer.createNewList') }}</q-tooltip>
            </q-btn>
          </q-item-label>
          <q-tabs
            v-if="!isMobile && listFilterTabs.length"
            v-model="listTypeFilter"
            dense
            class="text-grey list-filter-tabs"
            active-color="primary"
            indicator-color="primary"
            align="justify"
            narrow-indicator
            no-caps
            inline-label
          >
            <q-tab name="" :label="$t('drawer.filterAll')" class="list-filter-tab" />
            <q-tab
              v-for="tab in listFilterTabs"
              :key="tab.name"
              :name="tab.name"
              :icon="tab.icon"
              :aria-label="tab.title"
              class="list-filter-tab"
            >
              <q-tooltip v-if="!couch.navigating.value">{{ tab.title }}</q-tooltip>
            </q-tab>
          </q-tabs>
          <q-item v-if="listsLoading">
            <q-item-section avatar><q-spinner color="primary" size="sm" /></q-item-section>
            <q-item-section>{{ t('drawer.loadingLists') }}</q-item-section>
          </q-item>
          <q-item
            v-for="(list, index) in filteredUserLists"
            :key="list.guid"
            :data-tv-default="index === 0 && !isMobile ? '' : undefined"
            clickable
            dense
            :to="`/lists/${list.guid}`"
            v-close-popup
          >
            <q-item-section avatar>
              <q-icon name="mdi-format-list-bulleted" />
            </q-item-section>
            <q-item-section>
              <q-item-label>{{ list.name }}</q-item-label>
            </q-item-section>
          </q-item>
          <q-item v-if="!listsLoading && !filteredUserLists.length" disable>
            <q-item-section class="text-center">
              <q-item-label class="text-grey-6">{{ $t('drawer.noLists') }}</q-item-label>
              <q-item-label v-if="!userLists.length" caption>{{
                t('drawer.createFirstList')
              }}</q-item-label>
            </q-item-section>
          </q-item>
        </q-list>
      </q-card>
    </q-dialog>
  </q-layout>
</template>

<script setup>
import { shallowRef, ref, onMounted, onUnmounted, watch, computed, defineAsyncComponent } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { listItemTypeFromSearchResult, useListsStore } from 'src/features/library/lists/lists'
import { useSettingsStore } from 'src/features/settings/settings'
import DrawerItem from 'src/shared/navigation/DrawerItem.vue'
import NotificationCenter from 'src/features/notifications/NotificationCenter.vue'
import AccountButton from 'src/features/account/AccountButton.vue'
import PageToolbarTitle from 'src/shared/navigation/PageToolbarTitle.vue'
import { providePageTitle } from 'src/shared/navigation/usePageTitle'
import { providePartyConnection } from 'src/features/parties/usePartyWebSocket'
import PartyButton from 'src/features/parties/PartyButton.vue'
import RemoteControlButton from 'src/features/remote-control/RemoteControlButton.vue'
import CouchModeButton from 'src/shared/navigation/CouchModeButton.vue'
import GlobalBanners from 'src/features/notifications/GlobalBanners.vue'
import CouchSelectionBar from 'src/features/gaming/couch-play/CouchSelectionBar.vue'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { useAudioPlayerStore } from 'src/features/music/audioPlayer'
import { logger } from 'src/shared/utils/logger'
import { provideLayoutToolbar } from 'src/features/library/home/useLayoutEditor'
import { preparePageLayout } from 'src/features/library/home/homeSections'
import { isAndroidApp, isDesktopApp, isIosApp } from 'src/platform/runtime'
import { activeMobileTab } from 'src/shared/navigation/mobileNav'
import { useHeaderSearch } from 'src/features/search/useHeaderSearch'

import { useControllerActions, useCouchMode } from 'src/shared/navigation/useCouchMode'

const AudioPlayer = defineAsyncComponent(() => import('src/features/music/AudioPlayer.vue'))
const FriendRequestBanner = defineAsyncComponent(
  () => import('src/features/account/social/FriendRequestBanner.vue'),
)
const couch = useCouchMode()
const router = useRouter()
const route = useRoute()
const $q = useQuasar()
const { t } = useI18n()
const pageTitle = providePageTitle(route)
providePartyConnection()
const layoutEditor = provideLayoutToolbar()
const layoutEditMode = computed(() => layoutEditor.value?.editMode.value)
const layoutEditLabel = computed(() =>
  t(layoutEditMode.value ? 'pageLayouts.exitEditMode' : 'pageLayouts.editLayout'),
)
const authStore = useAuthStore()
const listsStore = useListsStore()
const settingsStore = useSettingsStore()
const audioPlayerStore = useAudioPlayerStore()
const remoteControl = useRemoteControlStore()
const showPlayer = computed(() => audioPlayerStore.isVisible || remoteControl.hasRemoteTarget)
// Keep the player in one DOM position so the browser retains the decoder and buffer.
const pinned = shallowRef(null)
const mini = computed(() => route.name !== 'play' && !!pinned.value)
const playerRoute = computed(() =>
  route.name === 'play' ? router.currentRoute.value : pinned.value,
)
async function minimize() {
  if (document.fullscreenElement) await document.exitFullscreen()
  pinned.value = router.currentRoute.value
  const back = router.options.history.state.back
  if (back && !back.startsWith('/play/')) router.back()
  else await router.replace('/')
}
watch(
  () => route.fullPath,
  () => {
    if (route.name === 'play') pinned.value = null
  },
)
watch(
  () => audioPlayerStore.isPlaying,
  (playing) => {
    if (playing && mini.value) pinned.value = null
  },
)

const {
  searchMode,
  searchQuery,
  searchInputRef,
  openSearch,
  closeSearch,
  updateSearch,
  submitSearch,
  controllerSearch,
} = useHeaderSearch(router)

const libraryIcons = {
  MOVIES: 'mdi-movie',
  SHOWS: 'mdi-television-classic',
  MUSIC: 'mdi-music',
  GAMES: 'mdi-gamepad-variant',
  BOOKS: 'mdi-book-open-page-variant',
}
const linksList = computed(() => {
  if (!settingsStore.availableLibrariesLoaded || !settingsStore.availableLibraries?.length)
    return []
  const allowed = authStore.user?.allowed_libraries
  return settingsStore.availableLibraries
    .filter(({ type, enabled }) => enabled && (!allowed?.length || allowed.includes(type)))
    .map(({ type }) => ({
      type,
      title: t(type.toLowerCase()),
      icon: libraryIcons[type] || 'mdi-folder',
      link: `/${type.toLowerCase()}`,
      name: listItemTypeFromSearchResult({ type }),
    }))
})

function prepareLibrary(type) {
  const connection = navigator.connection
  if (
    !authStore.isLoggedIn ||
    route.meta.localOnly ||
    document.hidden ||
    navigator.onLine === false ||
    connection?.saveData ||
    ['slow-2g', '2g', '3g'].includes(connection?.effectiveType)
  )
    return
  if (type ? route.params.mediaType === type.toLowerCase() : route.meta.isHome) return
  return preparePageLayout(authStore.isSuperuser, type)
}

// Android keeps its bottom bar even in landscape.
const nativeApp = isAndroidApp() || isDesktopApp()
// Keep one scroll container across orientation changes so the player stays mounted.
const mobileBrowser = Boolean($q.platform.is.mobile && !nativeApp && !isIosApp())
const mobileHeight = ref()
if (mobileBrowser && window.visualViewport) {
  const viewport = window.visualViewport
  const resize = () => {
    if (viewport.height > 0) mobileHeight.value = `${viewport.height}px`
  }
  resize()
  onMounted(() => viewport.addEventListener('resize', resize))
  onUnmounted(() => viewport.removeEventListener('resize', resize))
}
const isMobile = computed(() => isAndroidApp() || $q.screen.lt.md)
const librarySheetOpen = ref(false)
// Touch has no hover. While the picker is open, warm only its authorized
// layouts, one at a time. Leave the in-flight request usable on selection.
watch([librarySheetOpen, isMobile, linksList], async ([open, mobile, links], _, cleanup) => {
  if (!open || !mobile) return
  let active = true
  cleanup(() => {
    active = false
  })
  for (const { type } of links) {
    if (!active) break
    if ((await prepareLibrary(type)) === null) break
  }
})
const listTypeFilter = ref('')
const listFilterTabs = computed(() => linksList.value.filter((entry) => entry.name))
const canBrowse = computed(() =>
  Boolean(
    !searchMode.value && linksList.value.length && (route.meta.isHome || route.params.mediaType),
  ),
)

watch([() => route.fullPath, isMobile], () => {
  librarySheetOpen.value = false
  listTypeFilter.value = ''
})

function openLayoutSearch() {
  if (couch.navigating.value) couch.keyboard.value = controllerSearch()
  else openSearch()
}

useControllerActions((action, exit) => {
  if (exit && searchMode.value) closeSearch()
  else if (canBrowse.value && (action === 'leftBumper' || action === 'rightBumper')) {
    const tabs = ['/', ...linksList.value.map((item) => item.link)]
    const step = action === 'leftBumper' ? -1 : 1
    const index = Math.max(0, tabs.indexOf(route.path))
    router.push(tabs[(index + step + tabs.length) % tabs.length])
  } else if (action === 'search') couch.keyboard.value = controllerSearch()
  else if (action === 'menu' && authStore.isLoggedIn) librarySheetOpen.value = true
  else return false
  return true
})

const activeTab = computed(() =>
  activeMobileTab({
    path: route.path,
    searchOpen: searchMode.value,
    sheetOpen: librarySheetOpen.value,
  }),
)

/**
 * Destinations of the phone bottom bar.
 *
 * Search opens the header field instead of routing: the results page has no input of
 * its own, so a plain `/search` would land on an empty list.
 */
const mobileTabs = computed(() => [
  {
    key: 'home',
    label: t('mobileNav.home'),
    icon: 'mdi-home-outline',
    iconActive: 'mdi-home',
    active: activeTab.value === 'home',
    action: () => router.push('/'),
  },
  {
    key: 'search',
    label: t('mobileNav.search'),
    icon: 'mdi-magnify',
    iconActive: 'mdi-magnify',
    active: activeTab.value === 'search',
    action: openLayoutSearch,
  },
  {
    key: 'library',
    label: t('mobileNav.library'),
    icon: 'mdi-bookshelf',
    iconActive: 'mdi-bookshelf',
    active: activeTab.value === 'library',
    action: () => {
      librarySheetOpen.value = true
    },
  },
])

const userLists = computed(() => listsStore.getUserLists)

const filteredUserLists = computed(() => {
  if (!listTypeFilter.value) return userLists.value
  return userLists.value.filter(
    (list) => list.item_types && list.item_types.includes(listTypeFilter.value),
  )
})
const listsLoading = computed(() => listsStore.isLoading)

function createNewList() {
  $q.dialog({
    title: t('settings.createListTitle'),
    message: t('settings.createListMessage'),
    prompt: {
      model: '',
      type: 'text',
    },
    cancel: true,
    persistent: true,
  }).onOk(async (listName) => {
    if (!listName.trim()) return

    try {
      const response = await listsStore.createList({
        name: listName.trim(),
        description: '',
        list_type: 'user',
        visibility: 'private',
      })

      if (response.guid) router.push(`/lists/${response.guid}`)
    } catch (error) {
      logger.error('Failed to create list:', error)
    }
  })
}

const accountGuid = computed(() => (authStore.isLoggedIn ? authStore.user?.guid : null))
watch(
  accountGuid,
  (userGuid, previousGuid, cleanup) => {
    if (previousGuid) remoteControl.clearTargetDevice()
    if (!userGuid) return
    cleanup(() => listsStore.clearLists())
    void settingsStore.fetchAvailableLibraries()
    void settingsStore.fetchFriendsSettings()
  },
  { immediate: true },
)

// Personal lists can span many pages. Only the picker needs all of them.
watch([librarySheetOpen, accountGuid], ([open, userGuid]) => {
  if (open && userGuid && !listsStore.initialized && !listsStore.isLoading)
    void listsStore.fetchUserLists(userGuid)
})

// Global keyboard shortcut: '/' opens search
function handleGlobalKeydown(event) {
  // Ignore if search is already open
  if (searchMode.value) return

  // Ignore if focus is on an input, textarea, or contenteditable element
  const tag = document.activeElement?.tagName?.toLowerCase()
  const isEditable = document.activeElement?.isContentEditable
  if (tag === 'input' || tag === 'textarea' || tag === 'select' || isEditable) return

  if (event.key === '/') {
    event.preventDefault()
    openSearch()
  }
}

onMounted(async () => {
  document.addEventListener('keydown', handleGlobalKeydown)
  // Fetch system settings (site name)
  await settingsStore.fetchSiteName()
})

onUnmounted(() => {
  document.removeEventListener('keydown', handleGlobalKeydown)
})
</script>

<style lang="scss" scoped>
.main-shell.q-layout-container {
  height: 100vh;
  height: 100dvh;

  :deep(> .absolute-full > .scroll) {
    overscroll-behavior-y: contain;
  }
}

.stream-toolbar {
  max-width: var(--library-width);
  margin: auto;
  min-height: 60px;
  padding: 0 var(--library-gutter);
  gap: 6px;
}
.toolbar-heading.with-nav {
  flex: 0 1 auto;
  max-width: 32%;
  margin-right: clamp(16px, 2vw, 36px);
}
.library-nav {
  flex: 1 1 0;
  display: flex;
  gap: clamp(16px, 2vw, 36px);
  overflow: auto;
  scrollbar-width: none;
  min-width: 0;
}
.library-nav a,
.library-nav .lists-link {
  display: inline-flex;
  align-items: center;
  text-decoration: none;
  white-space: nowrap;
  min-height: 44px;
  color: #bbb;
  font-weight: 500;
}
.lists-link {
  padding: 0;
  background: none;
  border: 0;
  font: inherit;
  cursor: pointer;
}
.lists-dialog {
  width: min(94vw, 32rem);
  max-height: 78vh;
}
.library-nav .lists-link:hover,
.library-nav a:hover,
.library-nav a[aria-current='page'] {
  color: white;
}
@media (max-width: 1160px) {
  .library-nav {
    gap: 12px;
  }
  .toolbar-heading.with-nav {
    margin-right: 10px;
  }
}
@media (max-width: 960px) {
  .stream-toolbar {
    min-height: 54px;
    gap: 2px;
    padding: 0 8px;
  }
}

.list-filter-tabs {
  min-height: 32px;
  margin-bottom: 8px;
}
.list-filter-tab {
  min-width: 0;
  padding: 0 6px;
  min-height: 32px;
}

// Full-width search input in toolbar
.full-width-search {
  flex: 1;
  max-width: none;

  &:deep(.q-field__control) {
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.1);
    border: 1px solid rgba(255, 255, 255, 0.2);

    &:hover {
      background: rgba(255, 255, 255, 0.15);
      border-color: rgba(255, 255, 255, 0.3);
    }
  }

  &:deep(.q-field__native) {
    color: white;
    font-size: 16px;

    &::placeholder {
      color: rgba(255, 255, 255, 0.6);
    }
  }

  &:deep(.q-field__prepend),
  &:deep(.q-field__append) {
    .q-icon {
      color: rgba(255, 255, 255, 0.8);
    }

    .q-btn {
      transition: all 0.2s ease;

      &:hover {
        background: rgba(255, 255, 255, 0.1);
      }
    }
  }
}

.app-footer {
  z-index: 1500;
  padding-inline: env(safe-area-inset-left, 0px) env(safe-area-inset-right, 0px);

  // Quasar observes the content box. Inset changes must resize that box too.
  &::after {
    content: '';
    display: block;
    height: env(safe-area-inset-bottom, 0px);
  }
}

.mobile-nav__bar {
  position: relative;
  background: var(--q-dark);
  border-top: 1px solid rgba(255, 255, 255, 0.12);
  display: flex;
  align-items: stretch;
  min-height: 56px;
}

.mobile-nav__item {
  flex: 1 1 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  padding: 0;
  border: 0;
  background: transparent;
  color: rgba(255, 255, 255, 0.62);
  font-size: 11px;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
  transition: color 0.15s ease;

  &--active {
    color: var(--streamarr-primary-ink, var(--q-primary));
  }

  &:active {
    background: rgba(255, 255, 255, 0.06);
  }
}

.mobile-nav__label {
  line-height: 1.1;
}

.mobile-sheet {
  width: 100%;
  max-height: 70vh;
  overflow-y: auto;
  border-radius: 16px 16px 0 0;
  padding-bottom: env(safe-area-inset-bottom, 0px);
}
</style>
