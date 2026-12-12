<template>
  <div v-if="continueWatchingItems.length || !supportsGames" class="continue-watching-section">
    <div v-if="showTitle" class="section-header">
      <h4 class="section-title">{{ sectionTitle }}</h4>
    </div>
    <div v-if="continueWatchingItems.length > 0" class="continue-watching-scroll">
      <div v-for="item in continueWatchingItems" :key="item.guid" class="continue-watching-item">
        <q-card
          :data-couch-item="item.guid"
          @tv-play.stop="navigateToPlay(item)"
          :aria-label="
            item.live ? getTitle(item) + ' · ' + $t('viewingHistory.liveGame') : getTitle(item)
          "
          :aria-disabled="item.live?.devices >= 2"
          role="button"
          tabindex="0"
          @keydown.enter.prevent="navigateToDetail(item)"
          class="continue-watching-card cursor-pointer"
          flat
          @click="navigateToDetail(item)"
        >
          <q-img
            :src="getCardPosterUrl(item)"
            :alt="getTitle(item)"
            :ratio="isMusicItem(item) ? 1 : 16 / 9"
            class="rounded-borders"
            no-spinner
          >
            <!-- Dark gradient overlay -->
            <div class="absolute-full overlay-gradient"></div>

            <span v-if="item.live" class="live-game">
              <span class="live-dot" /> {{ $t('viewingHistory.liveGame') }}
            </span>
            <!-- Play button in center -->
            <q-icon
              v-if="!(item.live?.devices >= 2)"
              name="mdi-play-circle"
              size="48px"
              color="white"
              class="play-icon centered-icon"
              @click.stop="navigateToPlay(item)"
            />

            <!-- Bottom overlay with title and progress -->
            <div class="absolute-bottom content-overlay q-pa-sm">
              <div class="text-subtitle2 ellipsis-2-lines text-white">{{ getTitle(item) }}</div>
              <div v-if="['game', 'games'].includes(item.content_type)" class="text-caption">
                <div v-if="item.live?.context?.resolution">
                  {{ item.live.context.resolution }} · {{ item.live.context.fps }} FPS<br />
                  {{ item.live.context.ping }} ms · {{ item.live.context.loss }}%
                  {{ $t('playPage.packetLoss') }}
                </div>
                <q-icon name="mdi-gamepad-variant" />
                {{
                  $t(
                    item.live?.devices >= 2
                      ? 'viewingHistory.twoDevices'
                      : 'viewingHistory.continuePlaying',
                  )
                }}
              </div>
              <q-linear-progress
                v-else
                :value="item.progress_percentage / 100"
                color="primary"
                track-color="grey-8"
                size="4px"
                class="q-mt-sm"
              />
            </div>
          </q-img>
        </q-card>
        <button
          v-if="item.live?.devices === 1"
          type="button"
          class="takeover"
          :aria-label="$t('viewingHistory.takeOverGame') + ' · ' + getTitle(item)"
          @click="navigateToPlay(item, 'takeover')"
        >
          <q-icon name="mdi-monitor-share" />
          {{ $t('viewingHistory.takeOverGame') }}
        </button>
      </div>
    </div>
    <div v-else class="text-grey-6">{{ emptyPlaceholder }}</div>
  </div>
</template>

<script>
import { computed, defineComponent, ref, onBeforeUnmount, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from 'stores/auth'
import { useI18n } from 'vue-i18n'
import { useViewingHistory } from 'src/composables/useViewingHistory'
import { getArtworkImageUrl, getMediaImageUrl } from 'src/composables/useMediaFormatters'
import { getContinueWatching } from 'src/services/mediaComponentsService'
import { activeGames, gameRoute, mergeLiveGames } from 'src/services/gameSessions'
import { useInterval } from 'src/composables/useInterval'
import { logger } from 'src/utils/logger'

export default defineComponent({
  name: 'ContinueWatching',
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
    const { getPosterUrl, getTitle, navigateToPlay: playHistory, removeItem } = useViewingHistory()
    const authStore = useAuthStore()
    const router = useRouter()
    const history = ref([])
    const sessions = ref([])
    const supportsGames = computed(() => !props.contentType || props.contentType === 'game')
    const continueWatchingItems = computed(() => mergeLiveGames(history.value, sessions.value))
    let generation = 0
    let pending = null
    async function refreshSessions() {
      if (
        document.hidden ||
        !supportsGames.value ||
        !authStore.user?.guid ||
        pending === generation
      )
        return
      const version = generation
      pending = version
      try {
        const games = await activeGames()
        if (version === generation) sessions.value = games
      } catch {
        if (version === generation) sessions.value = []
      } finally {
        if (pending === version) pending = null
      }
    }
    const timer = useInterval(refreshSessions, 15000)
    function navigateToPlay(item, mode = 'join') {
      if (!item.live) return playHistory(item)
      if (item.live.devices < 2) return router.push(gameRoute(item.live, mode))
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
      if (!authStore.user) return

      loading.value = true
      try {
        const params = {}
        if (props.contentType) {
          params.content_type = props.contentType
        }
        const data = await getContinueWatching(params)
        // API returns paginated response with items array
        if (version === generation) history.value = data.items || data
      } catch (error) {
        logger.error('Failed to load continue watching items:', error)
      } finally {
        loading.value = false
      }
    }

    const removeFromContinueWatching = async (item) => {
      await removeItem(item, history)
    }

    watch(
      [() => props.contentType, () => authStore.user?.guid],
      () => {
        generation++
        history.value = []
        sessions.value = []
        timer.stop()
        if (!authStore.user?.guid) return
        loadContinueWatching(generation)
        if (supportsGames.value) {
          refreshSessions()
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
      return item.content_type === 'music'
    }

    function getCardPosterUrl(item) {
      if (item.live?.preview) return 'data:image/jpeg;base64,' + item.live.preview
      if (isMusicItem(item)) {
        // For music, prefer poster (album cover) over backdrop
        const mi = item.media_item
        if (mi?.poster_path) {
          return getArtworkImageUrl(mi.poster_path, { size: 'w300' })
        }
      }
      const media = item.media_item
      if (media?.backdrop_path) return getMediaImageUrl(media)
      const poster = getPosterUrl(item)
      return poster?.startsWith('/icons/favicon') ? undefined : poster
    }

    return {
      continueWatchingItems,
      supportsGames,
      loading,
      navigateToPlay,
      navigateToDetail,
      removeFromContinueWatching,
      getPosterUrl,
      getCardPosterUrl,
      getTitle,
      isMusicItem,
      sectionTitle,
      emptyPlaceholder,
    }
  },
})
</script>

<style scoped>
.live-game {
  position: absolute;
  top: 9px;
  left: 9px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: rgba(9, 13, 20, 0.85);
  color: white;
  font-size: 12px;
  font-weight: 600;
  line-height: 1;
  padding: 6px 9px;
  border-radius: 20px;
}
.live-dot {
  width: 7px;
  height: 7px;
  background: #ff525e;
  border-radius: 50%;
}

.continue-watching-card {
  background: linear-gradient(120deg, #30363d, #171a1f);
}

.continue-watching-scroll {
  display: flex;
  overflow-x: auto;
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

.takeover {
  position: absolute;
  right: 6px;
  top: 6px;
  z-index: 2;
  cursor: pointer;
  border: 1px solid #ffffff50;
  border-radius: 20px;
  color: white;
  background: #090d14e6;
  padding: 5px 8px;
  font-size: 12px;
}
.continue-watching-item {
  position: relative;
  flex: 0 0 clamp(210px, 22vw, 360px);
  min-width: 0;
}

.continue-watching-card {
  transition:
    transform 0.2s ease,
    box-shadow 0.2s ease;
  border-radius: 8px;
  overflow: hidden;
  position: relative;
}

.continue-watching-card:hover {
  transform: scale(1.025);
  box-shadow: 0 8px 25px rgba(0, 0, 0, 0.4);
}

.continue-watching-card[data-tv-focus] .play-icon,
.continue-watching-card:hover .play-icon {
  opacity: 1;
}

.continue-watching-card:hover .remove-btn {
  opacity: 1;
}

.poster-image {
  border-radius: 8px;
}

.overlay-gradient {
  background: linear-gradient(to bottom, transparent 0%, transparent 32%, rgba(0, 0, 0, 0.94) 100%);
}

.play-icon {
  opacity: 0;
  transition:
    opacity 0.2s ease,
    transform 0.2s ease;
  filter: drop-shadow(0 2px 8px rgba(0, 0, 0, 0.7));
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

.remove-btn {
  opacity: 0;
  transition: opacity 0.2s ease;
  background: rgba(0, 0, 0, 0.5) !important;
}

.content-overlay {
  background: transparent;
}

.ellipsis-2-lines {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 1.3;
}
</style>
