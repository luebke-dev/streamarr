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
        <q-card
          v-for="(item, index) in group"
          :key="item.guid"
          :data-couch-item="item.guid"
          data-tv-play
          @tv-play.stop="navigateToPlay(item)"
          :aria-label="
            isActive(item)
              ? getTitle(item) +
                ' · ' +
                $t(isParkedGame(item.live) ? 'common.parked' : 'viewingHistory.liveGame')
              : getTitle(item)
          "
          :aria-disabled="!!item.live && !canJoinGame(item.live)"
          :role="isMusicItem(item) ? 'group' : 'button'"
          :tabindex="isMusicItem(item) ? -1 : 0"
          @keydown.enter.self.prevent="navigateToDetail(item)"
          class="continue-watching-card cursor-pointer"
          :class="{ 'live-frame': isActive(item) }"
          flat
          @click="navigateToDetail(item)"
        >
          <div class="preview q--avoid-card-border">
            <ArtworkImage
              :src="getCardPosterUrl(item)"
              :alt="getTitle(item)"
              :ratio="group.length === 1 && isMusicItem(item) ? 1 : 16 / 9"
              class="rounded-borders"
              no-spinner
            >
              <LiveGamePreview
                v-if="item.live?.preview_ticket"
                :key="item.live.session_id"
                :session-id="item.live.session_id"
                :ticket="item.live.preview_ticket"
              />
              <LiveMediaPreview
                v-else-if="scenes.has(item)"
                :key="scenes.get(item).key"
                :path="scenes.get(item).path"
              />
              <q-linear-progress
                v-if="
                  !['game', 'games'].includes(item.content_type) && item.progress_percentage !== 0
                "
                :value="item.progress_percentage / 100"
                color="primary"
                track-color="grey-8"
                size="4px"
                class="absolute-bottom playback-progress"
              />
            </ArtworkImage>
            <span v-if="isParkedGame(item.live)" class="parked-game" aria-hidden="true">
              <q-icon name="mdi-pause-circle-outline" size="15px" />
              {{ $t('common.parked') }}
            </span>
            <template v-if="isMusicItem(item)">
              <button
                type="button"
                class="music-cover"
                :aria-label="getTitle(item)"
                @click.stop="navigateToDetail(item)"
              />
              <button
                type="button"
                class="play-icon music-play"
                :aria-label="$t('common.play') + ' · ' + getHistoryTitle(item)"
                @click.stop="navigateToPlay(item)"
              >
                <q-icon name="mdi-play-circle" size="40px" color="white" />
              </button>
            </template>
            <!-- QImg's overlay doesn't receive pointer events on icons. -->
            <q-icon
              v-else-if="!item.live || canJoinGame(item.live)"
              name="mdi-play-circle"
              size="48px"
              color="white"
              class="play-icon centered-icon"
              @click.stop="navigateToPlay(item)"
            />
            <q-icon
              v-if="group.length === 2 && index === 0"
              class="session-link"
              name="mdi-link-variant"
              aria-hidden="true"
            />
          </div>
          <PosterCaption
            :item="{
              title: getTitle(item),
              release_date: item.music_context?.release_date || item.media_item?.release_date,
              first_air_date: item.media_item?.first_air_date,
              year: item.media_item?.year,
            }"
            :credit="musicCredit(item)"
          />
          <div v-if="item.live && !canJoinGame(item.live)" class="text-caption">
            {{ $t('viewingHistory.twoDevices') }}
          </div>
        </q-card>
      </div>
    </div>
    <div v-else class="text-grey-6">{{ emptyPlaceholder }}</div>
  </div>
</template>

<script>
import { reportContinueCards } from './useContinueSelection'
import LiveMediaPreview from 'src/features/library/home/LiveMediaPreview.vue'
import LiveGamePreview from 'src/features/gaming/sessions/LiveGamePreview.vue'
import PosterCaption from 'src/features/library/artwork/PosterCaption.vue'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { computed, defineComponent, ref, onBeforeUnmount, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from 'src/shared/session/auth'
import { useI18n } from 'vue-i18n'
import { useViewingHistory } from 'src/features/playback/progress/useViewingHistory'
import {
  getArtworkImageUrl,
  getMediaImageUrl,
  playbackTypeFor,
} from 'src/shared/composables/useMediaFormatters'
import { getContinueWatching, getViewingHistory } from 'src/features/playback/progress/historyApi'
import {
  activeGames,
  canJoinGame,
  gameRoute,
  isParkedGame,
  mergeLiveGames,
} from 'src/features/gaming/sessions/gameSessions'
import { useActivePlayback } from 'src/features/library/home/useActivePlayback'
import { useInterval } from 'src/shared/composables/useInterval'
import { musicTags } from 'src/features/music/musicTracks'
import { logger } from 'src/shared/utils/logger'

export default defineComponent({
  name: 'ContinueWatching',
  components: { PosterCaption, ArtworkImage, LiveGamePreview, LiveMediaPreview },
  props: {
    contentType: {
      type: String,
      default: null, // null = all, 'movie' = only movies, 'episode' = only episodes
      validator: (value) => [null, 'movie', 'episode', 'game', 'music', 'book'].includes(value),
    },
    showTitle: {
      type: Boolean,
      default: true,
    },
  },
  setup(props) {
    const {
      getPosterUrl,
      getTitle: getHistoryTitle,
      navigateToPlay: playHistory,
    } = useViewingHistory()
    const getTitle = (item) => item.music_context?.title || getHistoryTitle(item)
    function musicCredit(item) {
      if (!item.music_context) return
      if (item.music_context.media_type === 'ARTISTS') return getHistoryTitle(item)
      const tags = musicTags(item.media_item)
      return (
        tags.album_artist || tags.artist || item.media_item?.description || getHistoryTitle(item)
      )
    }
    const authStore = useAuthStore()
    const router = useRouter()
    const history = ref([])
    const sessions = ref([])
    const supportsGames = computed(() => !props.contentType || props.contentType === 'game')
    const supportsSessions = computed(() => props.contentType !== 'book')
    const { playing, remote, companions, sceneFor } = useActivePlayback(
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
      playbackTypeFor(
        kind,
        kind === 'audio' ? 'music' : kind === 'audiobook_chapter' ? 'book' : null,
      )
    const liveMedia = computed(() => {
      const media = new Map()
      function add(guid, data) {
        const kind = liveKind(data.kind)
        if (kind && kind !== 'game' && (!props.contentType || props.contentType === kind)) {
          media.set(guid, data)
        }
      }
      for (const data of remote.value.values()) add(data.guid, data)
      for (const { session_id, context } of sessions.value) {
        const guid = companions.value.get(session_id)
        if (guid) add(guid, context.media)
      }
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
          guid &&
          items.find((item) => !item.live && !paired.has(item) && mediaIds(item).includes(guid))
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
    function navigateToPlay(item) {
      if (!item.live) return playHistory(item)
      if (canJoinGame(item.live)) return router.push(gameRoute(item.live))
      refreshSessions()
    }
    const loading = ref(false)

    const { t } = useI18n()

    const sectionTitle = computed(() => {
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

    function navigateToDetail(item) {
      if (item.live) return navigateToPlay(item)
      if (isMusicItem(item)) {
        const target = musicGroup(item) || item.media_item?.guid || item.song_guid
        if (target) return router.push(`/media/${target}`)
        return
      }
      // Navigate to the media item detail page (show for episodes, movie for movies)
      const guid = item.media_item?.guid || item.movie_guid || item.episode_guid
      if (guid) {
        // For episodes, navigate to the show (parent of parent)
        if (item.content_type === 'episode' && item.media_item?.parent_guid) {
          router.push(`/media/${item.media_item.parent_guid}`)
        } else {
          router.push(`/media/${guid}`)
        }
      }
    }

    function isMusicItem(item) {
      return playbackTypeFor(item.content_type, null) === 'music'
    }

    function getCardPosterUrl(item) {
      if (item.live?.preview) return 'data:image/jpeg;base64,' + item.live.preview
      if (isMusicItem(item)) {
        // For music, prefer poster (album cover) over backdrop
        const cover = item.music_context?.poster_path || item.media_item?.poster_path
        if (cover) return getArtworkImageUrl(cover, { size: 'w300' })
      }
      const media = item.media_item
      if (media?.backdrop_path) return getMediaImageUrl(media)
      if (item.content_type === 'episode' && media?.poster_path) {
        return getArtworkImageUrl(media.poster_path, { size: 'w500' })
      }
      const poster = getPosterUrl(item)
      return poster?.startsWith('/icons/favicon') ? undefined : poster
    }

    return {
      groups,
      scenes,
      canJoinGame,
      supportsGames,
      loading,
      navigateToPlay,
      navigateToDetail,
      getPosterUrl,
      getCardPosterUrl,
      getTitle,
      getHistoryTitle,
      musicCredit,
      isMusicItem,
      isActive,
      isParkedGame,
      sectionTitle,
      emptyPlaceholder,
    }
  },
})
</script>

<style scoped>
.session-pair > .continue-watching-card:first-child > .preview::after,
.continue-watching-item:not(.session-pair) > .live-frame > .preview::after {
  content: '';
  position: absolute;
  inset: 0;
  z-index: 1;
  pointer-events: none;
  padding: 3px;
  border-radius: 8px;
  background: linear-gradient(115deg, #18edce, #38a7ff 28%, #a777ff 55%, #ff59ad 78%, #ffab58);
  -webkit-mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  -webkit-mask-composite: xor;
  mask:
    linear-gradient(#fff 0 0) content-box,
    linear-gradient(#fff 0 0);
  mask-composite: exclude;
}

@media (prefers-reduced-motion: no-preference) {
  .session-pair > .continue-watching-card:first-child > .preview::after,
  .continue-watching-item:not(.session-pair) > .live-frame > .preview::after {
    animation:
      live-frame 1.6s ease-in-out infinite alternate,
      live-colors 9s linear infinite;
  }
}

@keyframes live-frame {
  from {
    opacity: 0.55;
  }
  to {
    opacity: 1;
  }
}

@keyframes live-colors {
  from {
    filter: hue-rotate(0deg);
  }
  to {
    filter: hue-rotate(360deg);
  }
}

.preview {
  position: relative;
  border-radius: 8px;
}

.parked-game {
  position: absolute;
  top: 8px;
  left: 8px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  background: #000c;
  border-radius: 12px;
  color: white;
  font-size: 12px;
  font-weight: 600;
  pointer-events: none;
}

.preview .rounded-borders {
  border-radius: inherit;
  background: linear-gradient(120deg, #30363d, #171a1f);
}

.preview :deep(.playback-progress) {
  position: absolute;
  padding: 0;
  bottom: 0;
}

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

.continue-watching-card {
  transition: transform 0.2s ease;
  border-radius: 8px;
  min-width: 0;
  background: transparent;
  position: relative;
}

.session-pair {
  flex-basis: min(100%, calc(2 * var(--card-width) + 2px));
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 2px;
  border-radius: 8px;
}

.session-pair .continue-watching-card:first-child .preview {
  border-radius: 8px 0 0 8px;
}

.session-pair .continue-watching-card:nth-child(2) .preview {
  border-radius: 0 8px 8px 0;
}

.session-pair .preview::after {
  width: calc(200% + 2px);
}

.session-pair .rounded-borders {
  min-height: var(--preview-height);
}

.session-link {
  position: absolute;
  top: 50%;
  left: calc(100% + 1px);
  transform: translate(-50%, -50%);
  z-index: 2;
  pointer-events: none;
  color: white;
  font-size: 17px;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: 1px solid #ffffff50;
  background: #101520;
  box-shadow: 0 2px 6px #0008;
}

.continue-watching-item:not(.session-pair) > .continue-watching-card:hover {
  transform: scale(1.025);
}

.continue-watching-card:focus-visible .play-icon,
.continue-watching-card[data-tv-focus] .play-icon,
.continue-watching-card:hover .play-icon {
  opacity: 1;
}

.play-icon {
  opacity: 0;
  transition:
    opacity 0.2s ease,
    transform 0.2s ease;
  filter: drop-shadow(0 2px 8px rgba(0, 0, 0, 0.7));
}

.music-cover,
.music-play {
  position: absolute;
  padding: 0;
  background: transparent;
  border: none;
  cursor: pointer;
}

.music-cover {
  inset: 0;
  border-radius: inherit;
}

.music-play {
  right: 4px;
  bottom: 6px;
  width: 44px;
  height: 44px;
  border-radius: 50%;
  opacity: 1;
}

.music-play:focus-visible,
.music-cover:focus-visible {
  outline: 2px solid white;
  outline-offset: -2px;
}

.centered-icon {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
}

.continue-watching-card:hover .centered-icon {
  transform: translate(-50%, -50%) scale(1.1);
}
@media (pointer: coarse) {
  .continue-watching-card .centered-icon {
    top: auto;
    left: auto;
    right: 6px;
    bottom: 8px;
    transform: none;
    opacity: 1;
  }
}
</style>
