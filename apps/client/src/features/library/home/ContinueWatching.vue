<template>
  <div
    v-if="groups.length || (!supportsGames && !['episode', 'music'].includes(contentType))"
    class="continue-watching-section"
  >
    <div v-if="showTitle" class="section-header">
      <h4 class="section-title">{{ sectionTitle }}</h4>
    </div>
    <div v-if="groups.length > 0" class="continue-watching-scroll">
      <div
        v-for="group in groups"
        :key="group[0].guid"
        class="continue-watching-item"
        :class="{
          'session-pair': group.length === 2,
          'music-card': group.length === 1 && isMusicItem(group[0]),
        }"
        :role="group.length === 2 ? 'group' : undefined"
        :aria-label="group.length === 2 ? $t('viewingHistory.sharedSession') : undefined"
      >
        <ContinueCard
          v-for="(item, index) in group"
          :key="item.guid"
          :item="item"
          :active="isActive(item)"
          :music="isMusicItem(item)"
          :scene="scenes.get(item)"
          :paired="group.length === 2"
          :leading="group.length === 2 && index === 0"
          @play="play(item, $event)"
        />
      </div>
    </div>
    <div v-else class="text-grey-6">{{ emptyPlaceholder }}</div>
  </div>
  <ContinueSessionDialog
    v-if="choice"
    :choice="choice"
    :busy="busy"
    :error="error"
    @choose="choose"
    @close="close"
  />
</template>

<script setup>
import { computed, ref, onBeforeUnmount, watch } from 'vue'
import { useAuthStore } from 'src/shared/session/auth'
import { useI18n } from 'vue-i18n'
import { playbackTypeFor } from 'src/shared/composables/useMediaFormatters'
import { getContinueWatching, getViewingHistory } from 'src/features/playback/progress/historyApi'
import { activeGames, mergeLiveGames } from 'src/features/gaming/sessions/gameSessions'
import { useInterval } from 'src/shared/composables/useInterval'
import { logger } from 'src/shared/utils/logger'
import { reportContinueCards } from './useContinueSelection'
import { useActivePlayback } from './useActivePlayback'
import { useContinueActions } from './useContinueActions'
import ContinueCard from './ContinueCard.vue'
import ContinueSessionDialog from './ContinueSessionDialog.vue'

const props = defineProps({
  contentType: {
    type: String,
    default: null, // null = all, 'movie' = only movies, 'episode' = only episodes
    validator: (value) => [null, 'movie', 'episode', 'game', 'music', 'book'].includes(value),
  },
  title: { type: String, default: null },
  showTitle: {
    type: Boolean,
    default: true,
  },
})

function isMusicItem(item) {
  return playbackTypeFor(item.content_type, null) === 'music'
}

const authStore = useAuthStore()
const history = ref([])
const sessions = ref([])
const supportsGames = computed(() => !props.contentType || props.contentType === 'game')
const supportsSessions = computed(() => props.contentType !== 'book')
const { playing, sources, companions, sceneFor } = useActivePlayback(
  () => (props.contentType !== 'game' ? authStore.user?.guid : null),
  sessions,
  () => loadContinueWatching(generation),
)
const mediaIds = (item) => [
  item.episode_guid,
  item.movie_guid,
  item.song_guid,
  item.media_item?.guid,
]
// The resume list drops completed titles and groups episodes and songs.
// Keep an exact, temporary row for a playing item outside the resume list.
const extra = ref(new Map())
const liveKind = (kind) =>
  playbackTypeFor(kind, kind === 'audio' ? 'music' : kind === 'audiobook_chapter' ? 'book' : null)
const liveMedia = computed(() => {
  const media = new Map()
  function add(guid, data) {
    const kind = liveKind(data.kind)
    if (kind && kind !== 'game' && (!props.contentType || props.contentType === kind)) {
      media.set(guid, data)
    }
  }
  for (const [guid, players] of sources.value) add(guid, players[0])
  return media
})
const musicGroup = (item) =>
  isMusicItem(item) ? item.music_context?.guid || item.media_item?.parent_guid : undefined
const continueWatchingItems = computed(() => {
  const active = []
  const shows = new Set()
  const music = new Set()
  const rows = [...extra.value.values(), ...history.value]
  for (const row of rows) {
    const id = mediaIds(row).find((guid) => liveMedia.value.has(guid))
    if (!id) continue
    let item = row
    if (isMusicItem(row)) {
      // A live companion can be another track on the same album. Retain
      // its precise position and use the album card's existing artwork.
      const parent = row.media_item?.parent_guid
      if (!row.music_context && parent) {
        const card = history.value.find((entry) => entry.media_item?.parent_guid === parent)
        if (card?.music_context) item = { ...row, music_context: card.music_context }
      }
      const key = musicGroup(item)
      if (key && music.has(key)) continue
      if (key) music.add(key)
    }
    if (item.show_guid) shows.add(item.show_guid)
    const position = liveMedia.value.get(id).position
    active.push(
      item.duration_seconds > 0 && Number.isFinite(position)
        ? {
            ...item,
            progress_seconds: position,
            progress_percentage: Math.min(100, (position * 100) / item.duration_seconds),
          }
        : item,
    )
  }
  const rest = history.value.filter((item) => {
    const ids = mediaIds(item)
    if (ids.some((id) => liveMedia.value.has(id)) || music.has(musicGroup(item))) return false
    return !shows.has(item.show_guid) || ids.some((id) => playing.value.has(id))
  })
  const combined = [...active, ...rest]
  return supportsGames.value ? mergeLiveGames(combined, sessions.value) : combined
})
reportContinueCards(continueWatchingItems)
const scenes = computed(() => {
  const previews = new Map()
  for (const item of continueWatchingItems.value) {
    if (!['movie', 'episode'].includes(item.content_type)) continue
    const scene = sceneFor(item.episode_guid || item.movie_guid || item.media_item?.guid)
    if (scene) previews.set(item, scene)
  }
  return previews
})
const groups = computed(() => {
  const items = continueWatchingItems.value
  if (props.contentType || !companions.value.size) return items.map((item) => [item])

  // A device playing the same show independently is not a game companion.
  // Only pair the exact media ID reported by this game session.
  const paired = new Set()
  const rows = []
  for (const game of items) {
    if (!game.live) continue
    const guid = companions.value.get(game.live.session_id)
    const media =
      guid && items.find((item) => !item.live && !paired.has(item) && mediaIds(item).includes(guid))
    if (media) paired.add(media)
    rows.push(media ? [game, media] : [game])
  }
  for (const item of items) if (!item.live && !paired.has(item)) rows.push([item])
  return rows
})
function isActive(item) {
  if (['game', 'games'].includes(item.content_type)) return Boolean(item.live)
  return mediaIds(item).some((id) => id && playing.value.has(id))
}
let generation = 0
let pending = null
async function refreshSessions() {
  if (
    document.hidden ||
    authStore.gamingEnabled === false ||
    !supportsSessions.value ||
    !authStore.user?.guid ||
    pending === generation
  )
    return
  const version = generation
  pending = version
  try {
    const games = await activeGames(supportsGames.value)
    if (version === generation) sessions.value = games
  } catch {
    if (version === generation) sessions.value = []
  } finally {
    if (pending === version) pending = null
  }
}
// Refresh session metadata, preview tickets and fallback snapshots independently of video.
const timer = useInterval(refreshSessions, 15000)
const previewTimer = useInterval(refreshSessions, 8500)
watch(
  () => sessions.value.length > 0,
  (live) => {
    if (live) {
      timer.stop()
      previewTimer.start()
    } else {
      previewTimer.stop()
      if (supportsSessions.value && authStore.user?.guid) timer.start()
    }
  },
)

const { choice, busy, error, close, play, choose } = useContinueActions(
  () => authStore.user?.guid,
  sources,
  refreshSessions,
)
const loading = ref(false)

const { t } = useI18n()

const sectionTitle = computed(() => {
  if (props.title) return props.title
  if (props.contentType === 'music') return t('viewingHistory.continueListening')
  if (props.contentType === 'game') return t('viewingHistory.continuePlaying')
  if (props.contentType === 'book') return t('viewingHistory.continueReading')
  return t('viewingHistory.continue')
})

const emptyPlaceholder = computed(() => {
  if (props.contentType === 'music') return t('viewingHistory.continueListeningPlaceholder')
  if (props.contentType === 'game') return t('viewingHistory.continuePlayingPlaceholder')
  if (props.contentType === 'book') return t('viewingHistory.continueReadingPlaceholder')
  return t('indexPage.continueWatchingPlaceholder')
})

const loadContinueWatching = async (version) => {
  if (!authStore.user || loading.value) return

  loading.value = true
  try {
    const params = { available_only: true }
    if (props.contentType) {
      params.content_type = props.contentType
    }
    const items = await getContinueWatching(params)
    if (version === generation) history.value = items
  } catch (error) {
    logger.error('Failed to load continue watching items:', error)
  } finally {
    if (version === generation) loading.value = false
  }
}

const pendingRows = new Set()
watch([liveMedia, history, loading], ([live, items, busy]) => {
  const known = new Set(items.flatMap(mediaIds))
  for (const guid of extra.value.keys()) {
    if (!live.has(guid) || known.has(guid)) extra.value.delete(guid)
  }
  if (busy || !authStore.user?.guid) return
  const version = generation
  for (const guid of live.keys()) {
    if (known.has(guid) || extra.value.has(guid) || pendingRows.has(guid)) continue
    pendingRows.add(guid)
    getViewingHistory({ content_guid: guid, current_only: true, per_page: 1 })
      .then(({ items }) => {
        const row = items?.[0]
        if (
          version === generation &&
          liveMedia.value.has(guid) &&
          row &&
          mediaIds(row).includes(guid) &&
          (!props.contentType || liveKind(row.content_type) === props.contentType) &&
          !history.value.some((entry) => mediaIds(entry).includes(guid))
        )
          extra.value.set(guid, row)
      })
      .catch(() => {
        /* Retry on the next session report. */
      })
      .finally(() => {
        if (version === generation) pendingRows.delete(guid)
      })
  }
})

// After a remote stop or episode change, retain the authoritative saved
// position. Ordinary position heartbeats never need a fresh history page.
watch(
  () => new Set(liveMedia.value.keys()),
  (live, before) => {
    if (!document.hidden && [...before].some((id) => !live.has(id))) {
      void loadContinueWatching(generation)
    }
  },
)

watch(
  [() => props.contentType, () => authStore.user?.guid],
  () => {
    generation++
    loading.value = false
    pendingRows.clear()
    extra.value.clear()
    history.value = []
    sessions.value = []
    timer.stop()
    if (!authStore.user?.guid) return
    const version = generation
    const loaded = loadContinueWatching(version)
    if (supportsSessions.value) {
      if (supportsGames.value) void refreshSessions()
      else
        void loaded.then(() => {
          if (version === generation) void refreshSessions()
        })
      timer.start()
    }
  },
  { immediate: true },
)
document.addEventListener('visibilitychange', refreshSessions)
onBeforeUnmount(() => {
  generation++
  document.removeEventListener('visibilitychange', refreshSessions)
})
</script>

<style scoped>
.continue-watching-scroll {
  display: flex;
  overflow-x: auto;
  --card-width: clamp(210px, 22vw, 360px);
  --preview-height: calc(var(--card-width) * 9 / 16);
  gap: 16px;
  padding: 12px 12px 12px 12px;
  margin: -12px -12px -4px -12px;
  scrollbar-width: thin;
}

.continue-watching-scroll::-webkit-scrollbar {
  height: 6px;
}

.continue-watching-scroll::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.2);
  border-radius: 3px;
}

.continue-watching-item {
  display: grid;
  position: relative;
  flex: 0 0 var(--card-width);
  min-width: 0;
}

.continue-watching-item.music-card {
  flex-basis: var(--preview-height);
}

.session-pair {
  flex-basis: min(100%, calc(2 * var(--card-width) + 2px));
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 2px;
  border-radius: 8px;
}
</style>
