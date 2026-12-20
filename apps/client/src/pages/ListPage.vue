<template>
  <div class="list-detail-page section-container">
    <MediaLoadingState v-if="loading" />
    <div v-else-if="error" role="alert" class="list-notice">
      <q-icon name="mdi-alert-circle-outline" size="38px" />
      <p>{{ error }}</p>
      <q-btn flat no-caps icon="mdi-refresh" :label="t('common.refresh')" @click="loadList" />
    </div>

    <template v-else-if="list">
      <header class="list-header">
        <q-btn
          flat
          round
          icon="mdi-arrow-left"
          class="list-back"
          :aria-label="t('listPage.backToLists')"
          @click="router.back()"
        />
        <div class="list-art" :class="{ mosaic: covers.length === 4 }" aria-hidden="true">
          <ArtworkImage v-for="url in covers" :key="url" :src="url" alt="" no-spinner>
            <template #error
              ><div class="absolute-full flex flex-center">
                <q-icon :name="listIcon" size="1em" /></div
            ></template>
          </ArtworkImage>
          <q-icon v-if="!covers.length" :name="listIcon" size="1em" />
        </div>
        <div class="list-identity">
          <div class="list-kind">{{ t(isPlaylist ? 'listPage.playlist' : 'listPage.list') }}</div>
          <h1>{{ getListName(list) }}</h1>
          <div class="list-meta">
            <span v-if="owner">{{ t('listPage.byUser', { name: owner }) }}</span>
            <span><q-icon :name="visibilityIcon" />{{ formatVisibility(list.visibility) }}</span>
            <span v-if="list.like_count"
              ><q-icon name="mdi-heart-outline" />{{ list.like_count }}</span
            >
            <span v-if="tags" class="list-tags"><q-icon name="mdi-tag-outline" />{{ tags }}</span>
          </div>
        </div>
        <p v-if="getListDescription(list)" class="list-description">
          {{ getListDescription(list) }}
        </p>
        <div v-if="canPlay || canEditList || authStore.isAuthenticated" class="list-actions">
          <q-btn
            v-if="canPlay"
            rounded
            unelevated
            no-caps
            icon="mdi-play"
            class="play-list"
            :label="t('common.play')"
            :aria-label="t('listPage.playPlaylist')"
            :loading="playingPlaylist"
            @click="playPlaylist"
          />
          <template v-if="canEditList">
            <q-btn
              unelevated
              no-caps
              rounded
              icon="mdi-plus"
              class="add-items"
              :label="t('common.add')"
              :aria-label="t('listPage.addItems')"
              @click="showAddItemDialog = true"
            />
            <q-btn
              flat
              round
              icon="mdi-dots-horizontal"
              :aria-label="t('common.actions')"
              aria-haspopup="menu"
            >
              <q-menu auto-close anchor="bottom right" self="top right" :offset="[0, 6]">
                <q-list dark>
                  <q-item clickable @click="editList">
                    <q-item-section avatar><q-icon name="mdi-pencil-outline" /></q-item-section>
                    <q-item-section>{{ t('listPage.editList') }}</q-item-section>
                  </q-item>
                  <q-item
                    v-if="list.list_type !== 'FAVORITES'"
                    clickable
                    class="text-red-4"
                    @click="confirmDeleteList"
                  >
                    <q-item-section avatar><q-icon name="mdi-delete-outline" /></q-item-section>
                    <q-item-section>{{ t('listPage.deleteList') }}</q-item-section>
                  </q-item>
                </q-list>
              </q-menu>
            </q-btn>
          </template>
          <q-btn
            v-else-if="authStore.isAuthenticated"
            flat
            round
            :icon="liked ? 'mdi-heart' : 'mdi-heart-outline'"
            :aria-label="t('listPage.like')"
            :aria-pressed="liked"
            :class="{ 'text-red-4': liked }"
            @click="likeList"
          />
        </div>
      </header>

      <div class="section-header list-tools">
        <h2 class="section-title">
          {{ t('common.items') }} <span>{{ itemCount }}</span>
        </h2>
        <div role="group" :aria-label="t('listPage.view')" class="list-views">
          <q-btn
            v-for="view in views"
            :key="view.value"
            :icon="view.icon"
            flat
            :aria-pressed="viewMode === view.value"
            :aria-label="t(view.label)"
            @click="viewMode = view.value"
          >
            <q-tooltip>{{ t(view.label) }}</q-tooltip>
          </q-btn>
        </div>
      </div>
      <template v-if="listItems.length">
        <SearchGrid
          v-if="viewMode === 'grid'"
          class="results-grid"
          :items="listItems"
          :card-type="cardType"
          v-slot="{ item }"
        >
          <div :key="item.guid" class="list-entry">
            <PosterCard
              :media="item.item_data"
              :title="getItemTitle(item)"
              :image-url="getItemPoster(item)"
              :type="cardType(item)"
              :subtitle="getItemYear(item)"
              :platforms="item.platforms"
              :couch-id="couchIdFor(item)"
              :couch-focused="couch.active.value && couch.focusId.value === couchIdFor(item)"
              @click="navigateToItem(item)"
            >
              <template v-if="canEditList" #actions>
                <q-btn
                  flat
                  no-caps
                  icon="mdi-playlist-remove"
                  v-close-popup
                  :label="t('listPage.removeFromList')"
                  @click="removeItem(item)"
                />
              </template>
            </PosterCard>
            <PosterCaption
              :item="{ ...item, title: getItemTitle(item) }"
              :subtitle="getItemYear(item)"
            />
            <q-btn
              v-if="canEditList && !item.item_data?.guid"
              class="absolute-top-right"
              round
              flat
              icon="mdi-playlist-remove"
              :aria-label="t('listPage.removeFromList')"
              @click="removeItem(item)"
            />
          </div>
        </SearchGrid>

        <q-table
          v-else
          flat
          dark
          class="list-table"
          row-key="guid"
          :columns="tableColumns"
          :rows="listItems"
          v-model:pagination="tablePagination"
          :rows-per-page-options="[25, 50, 100]"
          :loading="loadingItems"
          @request="onTableRequest"
          @row-click="(evt, row) => navigateToItem(row)"
        >
          <template #body-cell-title="props">
            <q-td :props="props" class="list-title-cell">
              <button
                type="button"
                class="list-title"
                :data-couch-item="couchIdFor(props.row)"
                @click.stop="navigateToItem(props.row)"
              >
                <ArtworkImage
                  v-if="getItemPoster(props.row)"
                  :src="getItemPoster(props.row)"
                  class="list-thumb"
                  alt=""
                />
                <q-icon v-else :name="listIcon" class="list-thumb" size="24px" />
                <span
                  >{{ props.value }}
                  <small v-if="$q.screen.lt.sm">{{ itemDetails(props.row) }}</small>
                </span>
              </button>
            </q-td>
          </template>
          <template #body-cell-actions="props">
            <q-td :props="props" auto-width>
              <q-btn
                flat
                round
                icon="mdi-playlist-remove"
                :aria-label="t('listPage.removeFromList') + ' · ' + getItemTitle(props.row)"
                @click.stop="removeItem(props.row)"
              >
                <q-tooltip>{{ t('listPage.removeFromList') }}</q-tooltip>
              </q-btn>
            </q-td>
          </template>
        </q-table>
      </template>
      <div v-if="itemsError" role="alert" class="list-notice">
        <p>{{ t('listPage.failedToLoadItems') }}</p>
        <q-btn flat no-caps icon="mdi-refresh" :label="t('common.refresh')" @click="retryItems" />
      </div>
      <div
        v-else-if="loadingItems"
        class="flex flex-center q-py-lg"
        role="status"
        :aria-label="t('common.loading')"
      >
        <q-spinner-dots size="32px" />
      </div>
      <div v-else-if="!listItems.length" class="list-notice">
        <q-icon :name="listIcon" size="42px" />
        <h3>{{ t('listPage.noItems') }}</h3>
        <p v-if="canEditList">{{ t('listPage.noItemsDesc') }}</p>
      </div>
      <PageEndTrigger v-else-if="viewMode === 'grid' && nextPage" @load="loadMoreGridItems" />
    </template>

    <ListItemPicker
      v-if="showAddItemDialog && list && canEditList"
      :key="list.guid"
      :list-guid="list.guid"
      @added="loadListItems"
      @close="showAddItemDialog = false"
    />
  </div>
</template>

<script setup>
import MediaLoadingState from 'src/components/MediaLoadingState.vue'
import ArtworkImage from 'src/components/ArtworkImage.vue'
import { ref, computed, watch, onMounted, onUnmounted, toRaw } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Dialog, useQuasar } from 'quasar'
import { useAuthStore } from 'src/stores/auth'
import { useListsStore } from 'src/stores/lists'
import ListItemPicker from 'src/components/ListItemPicker.vue'
import { useAudioPlayerStore } from 'src/stores/audioPlayer'
import PosterCaption from 'src/components/PosterCaption.vue'
import PosterCard from 'src/components/PosterCard.vue'
import { logger } from 'src/utils/logger'
import PageEndTrigger from 'src/components/PageEndTrigger.vue'
import SearchGrid from 'src/components/SearchGrid.vue'
import {
  getArtworkImageUrl,
  getItemType,
  playbackTypeFor,
} from 'src/composables/useMediaFormatters'
import { posterUrl } from 'src/utils/posters'
import { useListTranslation } from 'src/composables/useListTranslation'
import { useCouchMode } from 'src/composables/useCouchMode'

const couch = useCouchMode()
function couchIdFor(item) {
  return item.item_data?.guid || item.item_guid || item.guid
}

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const $q = useQuasar()
const authStore = useAuthStore()
const listsStore = useListsStore()
const audioPlayerStore = useAudioPlayerStore()

const { getListName, getListDescription, typeLabel } = useListTranslation()
const error = ref(null)
const viewMode = ref('grid')
const playingPlaylist = ref(false)
const showAddItemDialog = ref(false)
// The table replaces a page. The poster grid appends into the same store.
const tablePagination = ref({ page: 1, rowsPerPage: 50, rowsNumber: 0 })
const nextPage = ref(null)
const itemsError = ref(false)
const firstPageArt = ref([])
const views = [
  { value: 'grid', icon: 'mdi-view-grid-outline', label: 'listPage.gridView' },
  { value: 'table', icon: 'mdi-format-list-bulleted', label: 'listPage.tableView' },
]
const list = computed(() => listsStore.getCurrentList)
const listItems = computed(() => listsStore.getCurrentListItems)
const loading = computed(() => listsStore.isLoadingList)
const loadingItems = computed(() => listsStore.isLoadingItems)
const isPlaylistRoute = computed(() => route.path.startsWith('/playlists/'))
// Old links and the navigation drawer can open a playlist through /lists.
const playlistTag = 'streamarr:playlist'
const listTags = computed(() =>
  (list.value?.tags || '')
    .split(',')
    .map((tag) => tag.trim())
    .filter(Boolean),
)
const isPlaylist = computed(() => isPlaylistRoute.value || listTags.value.includes(playlistTag))
const tags = computed(() => listTags.value.filter((tag) => tag !== playlistTag).join(', '))
const listIcon = computed(() =>
  isPlaylist.value ? 'mdi-playlist-play' : 'mdi-format-list-bulleted',
)
const visibilityIcon = computed(() => {
  if (list.value?.visibility === 'PUBLIC') return 'mdi-earth'
  return list.value?.visibility === 'UNLISTED' ? 'mdi-link-variant' : 'mdi-lock-outline'
})
const owner = computed(() => {
  const account = list.value?.owner
  if (!account || list.value.visibility !== 'PUBLIC') return ''
  return (
    account.preferred_username || [account.first_name, account.last_name].filter(Boolean).join(' ')
  )
})
const itemCount = computed(() => tablePagination.value.rowsNumber ?? list.value?.item_count ?? 0)
const canPlay = computed(() => isPlaylist.value && itemCount.value > 0)
const liked = computed(
  () =>
    list.value?.user_interactions?.some(
      (entry) => entry.interaction_type === 'like' && entry.user_guid === authStore.user?.guid,
    ) || false,
)

const canEditList = computed(() => {
  if (!list.value || !authStore.user || !authStore.isAuthenticated) return false
  return list.value.owner_guid === authStore.user.guid || authStore.user.is_superuser
})

const covers = computed(() => {
  const custom = getArtworkImageUrl(list.value?.poster_path)
  if (custom) return [custom]
  return firstPageArt.value.slice(0, firstPageArt.value.length >= 4 ? 4 : 1)
})

const tableColumns = computed(() => {
  const columns = [{ name: 'title', label: t('common.title'), field: getItemTitle, align: 'left' }]
  if (!$q.screen.lt.sm) {
    columns.push(
      {
        name: 'type',
        label: t('common.type'),
        field: (row) => typeLabel(row.item_type),
        align: 'left',
      },
      { name: 'year', label: t('common.year'), field: getItemYear, align: 'left' },
    )
  }
  if (canEditList.value) columns.push({ name: 'actions', field: 'guid', label: '', align: 'right' })
  return columns
})

function cardType(item) {
  return getItemType({ type: item.item_data?.media_type || item.item_type })
}

function itemDetails(item) {
  return [typeLabel(item.item_type), getItemYear(item)].filter(Boolean).join(' · ')
}

function getItemPoster(item) {
  if (!item.item_data) return null
  return posterUrl({ type: item.item_type, ...item.item_data }, () =>
    getArtworkImageUrl(item.item_data.poster_path),
  )
}

function getItemTitle(item) {
  return item.item_data?.title || item.item_data?.name || t('listPage.unknownItem')
}

function getItemYear(item) {
  return String(item.item_data?.release_date || item.item_data?.first_air_date || '').slice(0, 4)
}

// Format visibility
function formatVisibility(visibility) {
  switch (visibility) {
    case 'PUBLIC':
      return t('listPage.public')
    case 'PRIVATE':
      return t('listPage.private')
    case 'UNLISTED':
      return t('listPage.unlisted')
    default:
      return visibility
  }
}

// Navigate to item detail page
function navigateToItem(item) {
  if (!item.item_data) return
  router.push(`/media/${item.item_data.guid}`)
}

function queueItemToAudioTrack(item) {
  return {
    guid: item.media_item_guid,
    title: item.title || t('listPage.unknownItem'),
    artist: list.value ? getListName(list.value) : '',
    albumTitle: list.value ? getListName(list.value) : '',
    albumArt: item.poster_path || item.backdrop_path || null,
    duration: item.duration_seconds || 0,
    mediaType: item.item_type,
  }
}

async function playPlaylist() {
  if (!list.value || playingPlaylist.value) return

  playingPlaylist.value = true
  try {
    const queue = await listsStore.fetchPlaylistQueue(list.value.guid)
    if (!queue || !queue.items || queue.items.length === 0 || !queue.current_item) {
      $q.notify({ type: 'warning', message: t('listPage.playlistEmpty') })
      return
    }

    const audioItems = queue.items.filter((item) => item.item_type === 'music')
    if (audioItems.length === queue.items.length) {
      const tracks = queue.items.map(queueItemToAudioTrack)
      const startIndex = Math.min(queue.start_index || 0, tracks.length - 1)
      await audioPlayerStore.play(tracks[startIndex], tracks)
      return
    }

    const current = queue.current_item
    router.push({
      path: `/play/${current.media_item_guid}`,
      query: {
        type: playbackTypeFor(current.item_type),
        playlist: list.value.guid,
        playlist_index: queue.start_index || 0,
      },
    })
  } catch (err) {
    logger.error('Error playing playlist:', err)
    $q.notify({
      type: 'negative',
      message: err.response?.data?.detail || t('listPage.failedToPlayPlaylist'),
    })
  } finally {
    playingPlaylist.value = false
  }
}

// Load single list from server using store
async function loadList() {
  const listId = route.params.guid
  if (!listId) {
    error.value = t('listPage.noListIdProvided')
    return
  }

  error.value = null
  showAddItemDialog.value = false
  firstPageArt.value = []
  listsStore.clearCurrentList()
  try {
    if (isPlaylistRoute.value) {
      await listsStore.fetchPlaylist(listId)
    } else {
      await listsStore.fetchList(listId)
    }
  } catch (err) {
    if (route.params.guid !== listId) return
    logger.error('Error loading list:', err)
    error.value = err.response?.data?.detail || t('listPage.failedToLoadList')
  }
}

// Keep the cover stable when paging through the table.
function rememberCover() {
  firstPageArt.value = [
    ...new Set(listItems.value.slice(0, 50).map(getItemPoster).filter(Boolean)),
  ].slice(0, 4)
}

async function fetchItemsPage(page, append = false) {
  const current = list.value
  if (!current) return
  const mode = viewMode.value
  itemsError.value = false
  try {
    const fetch = isPlaylist.value ? listsStore.fetchPlaylistItems : listsStore.fetchListItems
    const result = await fetch(current.guid, page, tablePagination.value.rowsPerPage, { append })
    if (!result || current !== list.value || mode !== viewMode.value) return
    if (page === 1) rememberCover()
    tablePagination.value.page = page
    tablePagination.value.rowsNumber = result.total
    nextPage.value = result.items.length && page < result.totalPages ? page + 1 : null
  } catch (err) {
    if (current === list.value && mode === viewMode.value) itemsError.value = true
    logger.error('Error loading list items:', err)
  }
}

function loadListItems() {
  nextPage.value = null
  tablePagination.value.page = 1
  tablePagination.value.rowsNumber = list.value?.item_count ?? 0
  return fetchItemsPage(1)
}

function loadMoreGridItems() {
  if (!loadingItems.value && !itemsError.value && viewMode.value === 'grid' && nextPage.value) {
    return fetchItemsPage(nextPage.value, true)
  }
}

function retryItems() {
  if (nextPage.value && viewMode.value === 'grid' && listItems.value.length) {
    return fetchItemsPage(nextPage.value, true)
  }
  return fetchItemsPage(tablePagination.value.page)
}

function onTableRequest({ pagination }) {
  tablePagination.value = pagination
  return fetchItemsPage(pagination.page)
}

// Edit list
async function editList() {
  const { default: EditListDialog } = await import('src/components/EditListDialog.vue')
  Dialog.create({
    component: EditListDialog,
    componentProps: {
      list: { ...toRaw(list.value), tags: tags.value },
      playlist: isPlaylist.value,
    },
  }).onOk(() => {
    loadList()
  })
}

// Like list using store
async function likeList() {
  try {
    await listsStore.toggleListLike(list.value.guid)
  } catch (err) {
    logger.error('Error liking list:', err)
  }
}

// Remove item from list using store
async function removeItem(item) {
  try {
    const current = list.value
    await listsStore.removeItemFromList(current.guid, item.guid)
    if (current !== list.value) return
    const pagination = tablePagination.value
    pagination.rowsNumber = Math.max(0, pagination.rowsNumber - 1)
    if (viewMode.value === 'table') {
      const last = Math.max(1, Math.ceil(pagination.rowsNumber / pagination.rowsPerPage))
      await fetchItemsPage(Math.min(pagination.page, last))
    } else {
      rememberCover()
      // Deletion shifts server offsets. Refill the partial page before advancing.
      if (listItems.value.length < pagination.rowsNumber) {
        const page = Math.floor(listItems.value.length / pagination.rowsPerPage) + 1
        await fetchItemsPage(page, true)
      }
    }
  } catch (err) {
    logger.error('Error removing item:', err)
    $q.notify({ type: 'negative', message: t('listPage.failedToRemoveItem') })
  }
}

// Confirm delete list
function confirmDeleteList() {
  if (!list.value) return

  Dialog.create({
    title: t('listPage.deleteListTitle'),
    message: t('listPage.deleteListConfirm', { name: getListName(list.value) }),
    cancel: true,
    persistent: true,
    color: 'negative',
    ok: {
      label: t('listPage.deleteBtn'),
      color: 'negative',
    },
  }).onOk(async () => {
    await deleteList()
  })
}

// Delete list using store
async function deleteList() {
  if (!list.value) return

  try {
    await listsStore.deleteList(list.value.guid)
    router.push('/')
  } catch (err) {
    logger.error('Error deleting list:', err)
  }
}

watch([list, viewMode], ([current]) => {
  if (current) loadListItems()
})

// Clean up when component unmounts
onUnmounted(() => {
  listsStore.clearCurrentList()
})

// Initialize auth store when component mounts
onMounted(async () => {
  try {
    if (!authStore.initialized) {
      await authStore.initialize()
    }
  } catch (err) {
    logger.error('Failed to initialize auth store:', err)
  }
})

// Watch route changes to reload list
watch(
  [() => route.params.guid, isPlaylistRoute],
  ([newGuid]) => {
    if (newGuid) loadList()
  },
  { immediate: true },
)
</script>

<style lang="scss" scoped>
.list-detail-page {
  --muted: #a4a8b2;
  --line: #ffffff17;
  --accent: #82bcff;
  color: #f5f6f8;
  padding-top: clamp(16px, 2.5vw, 36px);
}
.list-header {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  grid-template-areas: 'cover name' 'cover about' 'cover actions';
  align-items: center;
  column-gap: clamp(22px, 2.5vw, 40px);
  position: relative;
  padding-bottom: clamp(22px, 2.5vw, 36px);
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.list-back {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 1;
  background: #07090cbd;
}
.list-art {
  grid-area: cover;
  width: clamp(178px, 15vw, 218px);
  aspect-ratio: 1;
  display: grid;
  align-items: center;
  justify-items: center;
  color: var(--accent);
  font-size: clamp(42px, 5vw, 72px);
  background: linear-gradient(140deg, #1a304a, #10151c);
  border-radius: 16px;
  overflow: hidden;
  .q-img {
    width: 100%;
    height: 100%;
    min-height: 0;
  }
  &.mosaic {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    grid-template-rows: repeat(2, minmax(0, 1fr));
    gap: 2px;
    background: #111419;
    font-size: 30px;
  }
}
.list-identity {
  grid-area: name;
  align-self: end;
}
.list-kind {
  font-size: 0.79rem;
  font-weight: 600;
  color: var(--accent);
  letter-spacing: 0.045em;
}
h1 {
  margin: 4px 0 10px;
  font-size: clamp(2rem, 3.2vw, 3.5rem);
  line-height: 1.1;
  font-weight: 750;
  letter-spacing: -0.035em;
}
.list-meta,
.list-meta span,
.list-actions {
  display: flex;
  align-items: center;
}
.list-meta {
  flex-wrap: wrap;
  gap: 5px 16px;
  color: var(--muted);
  font-size: 14px;
  span {
    gap: 5px;
  }
  .q-icon {
    font-size: 17px;
  }
}
.list-description {
  grid-area: about;
  margin: 12px 0 0;
  color: #c3c6ce;
  max-width: 76ch;
  line-height: 1.55;
}
.list-actions {
  grid-area: actions;
  align-self: start;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 20px;
  .q-btn {
    min-height: 44px;
    font-size: 15px;
    font-weight: 600;
  }
  .play-list {
    background: #f5f7fb;
    color: #0c0d0f;
  }
  .add-items {
    background: #ffffff16;
  }
}
.list-tools {
  margin-top: 20px;
}
.section-title span {
  color: var(--muted);
  font-size: 0.8em;
  font-weight: 500;
  margin-left: 6px;
}
.list-views {
  display: flex;
  padding: 3px;
  background: #111316;
  border-radius: 12px;
  .q-btn {
    width: 44px;
    min-height: 38px;
    color: var(--muted);
    border-radius: 9px;
  }
  [aria-pressed='true'] {
    background: #1b324c;
    color: var(--accent);
  }
}
.list-entry {
  position: relative;
  min-width: 0;
}
.list-table {
  background: transparent;
  color: inherit;
  :deep(th) {
    color: var(--muted);
    font-size: 13px;
  }
  :deep(td),
  :deep(th),
  :deep(.q-table__bottom) {
    border-color: var(--line);
  }
  :deep(tbody tr) {
    cursor: pointer;
  }
  :deep(.q-table__bottom) {
    padding-inline: 0;
    justify-content: flex-end;
  }
  .list-title-cell {
    white-space: normal;
    padding-block: 9px;
  }
}
.list-title {
  color: inherit;
  background: transparent;
  padding: 0;
  border: 0;
  display: flex;
  gap: 14px;
  align-items: center;
  width: 100%;
  cursor: pointer;
  text-align: left;
  font-size: 15px;
  font-weight: 600;
  overflow-wrap: anywhere;
  small {
    display: block;
    margin-top: 4px;
    font-size: 13px;
    color: var(--muted);
    font-weight: 400;
  }
  &:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 3px;
  }
}
.list-thumb {
  width: 44px;
  height: 56px;
  border-radius: 6px;
  flex-shrink: 0;
}
.list-notice {
  text-align: center;
  padding-block: 48px;
  color: var(--muted);
  h3 {
    font-size: 18px;
    font-weight: 600;
    color: white;
    line-height: 1.3;
  }
}
@media (max-width: 680px) {
  .list-header {
    grid-template-areas: 'cover name' 'about about' 'actions actions';
    column-gap: 16px;
  }
  .list-art {
    width: clamp(88px, 26vw, 136px);
    border-radius: 12px;
  }
  .list-back {
    left: 3px;
    top: 3px;
    min-width: 32px;
    min-height: 32px;
    font-size: 12px;
  }
  .list-identity {
    align-self: center;
  }
  .list-meta {
    font-size: 13px;
    gap: 4px 10px;
  }
  h1 {
    font-size: clamp(1.45rem, 6vw, 1.95rem);
    margin-block: 5px 8px;
  }
  .list-description {
    margin-top: 16px;
  }
  .list-actions {
    gap: 6px;
    margin-top: 16px;
    .q-btn {
      font-size: 14px;
    }
    .q-btn--rounded {
      flex: 1 1 auto;
      padding: 6px 10px;
    }
    :deep(.on-left) {
      margin-right: 5px;
    }
  }
  .list-table :deep(td),
  .list-table :deep(th) {
    padding-inline: 2px;
  }
}
@media (max-width: 359px) {
  .list-actions .add-items :deep(.q-icon) {
    display: none;
  }
  .list-actions .q-btn--rounded {
    padding: 5px 7px;
  }
}
</style>
