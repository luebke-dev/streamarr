<template>
  <div class="media-detail-page">
    <!-- Loading Indicator -->
    <div v-if="loading && preview" class="media-detail-content" aria-busy="true">
      <MediaHeroSection
        :game="getItemType(preview) === 'game'"
        :poster-url="getPosterUrl(preview)"
        :backdrop-url="getBackdropUrl(preview)"
        :title="preview.title"
        :original-title="preview.original_title"
        :tagline="preview.tagline"
      >
        <template #meta-chips>
          <div class="ellipsis-3-lines">{{ preview.description }}</div>
        </template>
      </MediaHeroSection>
      <MediaCastRow v-if="preview.cast?.length" :cast-members="preview.cast" />
    </div>
    <MediaLoadingState v-else-if="loading" />

    <!-- Error State -->
    <MediaErrorState
      v-else-if="error"
      :message="error"
      :back-label="backLabel"
      :back-route="backRoute"
    />

    <!-- Media Details -->
    <div v-else-if="mediaItem" class="media-detail-content">
      <!-- Hero Section -->
      <MediaHeroSection
        :backdrop-url="heroBackdropUrl"
        :poster-url="heroPosterUrl"
        :season-show="isSeason ? showItem : null"
        :title="heroTitle"
        :game="isGame"
        :music="isMusicType"
        :height="isMusicType ? 'auto' : undefined"
        :logo-path="!isSeason && !isEpisode ? mediaItem.extra_data?.logo_path : null"
        :original-title="isEpisode || isSong ? mediaItem.title : mediaItem.original_title"
        :tagline="mediaItem.tagline"
        :placeholder-icon="placeholderIcon"
        :placeholder-text="placeholderText"
        :poster-width="isMusicType ? 'clamp(180px,16vw,258px)' : '150px'"
        :poster-height="isMusicType ? 'clamp(180px,16vw,258px)' : '225px'"
      >
        <template #back-button>
          <q-btn
            icon="mdi-arrow-left"
            :aria-label="$t('common.back')"
            :label="$q.screen.gt.sm ? $t('common.back') : ''"
            flat
            dense
            size="md"
            text-color="white"
            class="no-background"
            @click="returnToLibrary"
          />
        </template>

        <template v-if="isMusicType" #pre-title>
          <div class="record-credit">
            <span>{{ $t(isArtist ? 'audioPlayer.artistType' : isAlbum ? 'audioPlayer.albumType' : 'audioPlayer.trackType') }}</span>
            <router-link v-if="isSong && showItem && showItem.guid !== parentItem?.guid" :to="'/media/'+showItem.guid">{{ showItem.title }}</router-link>
            <router-link v-if="parentItem" :to="'/media/'+parentItem.guid">{{ parentItem.title }}</router-link>
          </div>
        </template>

        <template #meta-chips>
          <MediaMetaChips
            :year="mediaYear"
            :status="isMovie && mediaStatus === 'released' ? null : mediaStatus"
            :status-label="mediaStatusLabel"
            :status-color="mediaStatusColor"
            :content-rating="mediaItem?.content_rating"
            :min-age="mediaItem?.min_age"
            chip-size="sm"
          >
            <template #custom-chips>
              <q-chip
                v-if="isGame && mediaItem.availability_status === 'available'"
                icon="mdi-check"
                color="positive"
                text-color="white"
                size="sm"
                >{{ $t('playPage.gameInstalled') }}</q-chip
              >
              <q-chip v-if="isGame && mediaItem.availability_status === 'downloadable'" size="sm">{{
                $t('viewingHistory.gameDownload')
              }}</q-chip>
              <q-chip v-if="isGame && lastPlayed" size="sm"
                >{{ $t('playPage.gameLastPlayed') }} · {{ lastPlayed }}</q-chip
              >
              <q-chip
                v-if="isMovie && mediaItem.runtime"
                :label="formatRuntime(mediaItem.runtime)"
                color="info"
                text-color="white"
                size="sm"
                class="q-mr-sm"
              />
              <q-chip
                v-if="isAlbum && children.length > 0"
                :label="[$t('audioPlayer.trackCount', children.length), albumLength].filter(Boolean).join(' · ')"
                color="info"
                text-color="white"
                size="sm"
                class="q-mr-sm"
              />
              <q-chip
                v-if="mediaItem.genres && mediaItem.genres.length > 0"
                :label="formatGenres(mediaItem.genres)"
                color="grey-7"
                text-color="white"
                size="sm"
              />
              <q-chip
                v-for="platform in mediaItem.platforms || []"
                :key="platform.id"
                color="blue-grey-7"
                text-color="white"
                size="sm"
              >
                <q-avatar v-if="platform.logo_url" size="18px" class="q-mr-xs">
                  <ArtworkImage :src="platform.logo_url" :alt="platform.name" fit="contain" />
                </q-avatar>
                <q-icon v-else name="mdi-gamepad-variant" size="14px" class="q-mr-xs" />
                {{ platform.name }}
              </q-chip>
            </template>
          </MediaMetaChips>
        </template>

        <template #actions>
          <div v-if="(episode || progress) && !isUnavailable && (isMovie || isEpisode || isShow || isSeason)" class="resume-line">
            <strong v-if="episode">{{ episode.title }}</strong>
            <template v-if="progress?.ratio">
              <q-linear-progress rounded size="5px" :value="progress.ratio" color="primary" track-color="grey-6" />
              <span>{{ $t('mediaDetail.remainingMinutes', { count: progress.minutes }) }}</span>
            </template>
          </div>
          <MediaActionButtons
            :show-play="hasPlayableContent || isUnavailable"
            :show-add-to-list="true"
            :show-favorite="feedbackSupported"
            :show-played="!isGame && !isContainerType && !isUnavailable"
            :show-instant-mix="!isGame && !isContainerType && !isUnavailable"
            :show-refresh-metadata="authStore.isSuperuser"
            :show-admin="showAdminTools"
            @admin="adminOpen = true"
            :is-favorited="isFavorited"
            :monitored="favoriteMonitored"
            :is-played="isPlayed"
            :favorite-loading="togglingFavorite"
            :played-loading="togglingPlayed"
            :instant-mix-loading="loadingInstantMix"
            :refresh-metadata-loading="refreshingMetadata"
            :play-loading="isSearching || ((isGame || isMusicType) && playingMedia)"
            :play-label="
              isUnavailable
                ? availability?.is_watched
                  ? $t('mediaDetail.watching')
                  : $t('mediaDetail.notifyWhenAvailable')
                : playButtonLabel
            "
            :play-icon="
              isUnavailable
                ? availability?.is_watched
                  ? 'mdi-bell-check'
                  : 'mdi-bell-outline'
                : 'mdi-play'
            "
            :play-color="
              isUnavailable ? (availability?.is_watched ? 'positive' : 'grey-7') : 'primary'
            "
            :play-outline="isUnavailable && !availability?.is_watched"
            @play="isUnavailable ? toggleWatch() : playMedia()"
            @add-to-list="addToList"
            @toggle-favorite="toggleFavorite"
            @toggle-played="togglePlayed"
            @instant-mix="playInstantMix"
            @refresh-metadata="refreshMetadata()"
          >
            <template #feedback>
              <MediaFeedbackButtons
                v-if="mediaItem.guid && feedbackSupported"
                :key="mediaItem.guid"
                :guid="mediaItem.guid"
                :user-data="playbackData"
                @changed="playbackData = { ...playbackData, ...$event }"
              />
            </template>
            <template #custom-actions>
              <MusicQueueButton
                v-if="canQueue && isMusicType && !isUnavailable"
                @queue="queueMusic"
              />
              <q-btn
                v-if="showOffline"
                data-test="offline-download"
                :outline="downloadStatus !== 'ready'"
                :color="downloadStatus === 'ready' ? 'positive' : 'grey-7'"
                :icon="downloadStatus === 'ready' ? 'mdi-download-circle-outline' : 'mdi-download'"
                :aria-label="downloadLabel"
                :loading="downloadBusy && downloadStatus !== 'downloading'"
                :disable="downloadStatus === 'queued' || downloadStatus === 'downloading'"
                size="md"
                @click="downloadStatus !== 'ready' && startDownload()"
              >
                <q-circular-progress
                  v-if="downloadStatus === 'downloading'"
                  class="absolute-center"
                  color="primary"
                  track-color="grey-8"
                  size="42px"
                  :thickness="0.13"
                  :value="downloadProgress"
                  :aria-label="downloadLabel"
                />
                <q-tooltip>{{ downloadLabel }}</q-tooltip>
                <q-menu v-if="downloadStatus === 'ready'" auto-close>
                  <q-list>
                    <q-item clickable @click="removeDownload()">
                      <q-item-section avatar><q-icon name="mdi-delete-outline" /></q-item-section>
                      <q-item-section>{{ $t('mediaDetail.removeDownload') }}</q-item-section>
                    </q-item>
                  </q-list>
                </q-menu>
              </q-btn>
              <MediaReview
                :key="availability?.target_guid || mediaItem.guid"
                :item="mediaItem"
                :admin="authStore.isSuperuser"
                :target="availability?.target_guid || mediaItem.guid"
                :requestable="availability?.status === 'request' && downloadStatus !== 'ready'"
              />
              <q-btn
                v-if="gameSession"
                outline
                icon="mdi-plus"
                :label="$t('viewingHistory.newGameSession')"
                :disable="playingMedia"
                @click="playMedia(true)"
              />
            </template>
          </MediaActionButtons>
          <div v-if="showOffline && downloadError" class="text-negative text-caption" role="alert">
            {{ downloadError }}
          </div>
          <PlaybackChoices v-if="(isMovie || isEpisode) && !isUnavailable" :key="mediaItem.guid" :files="files" :runtime="mediaItem.runtime" :user-data="playbackData" @change="playQuery=$event" />
        </template>
      </MediaHeroSection>

      <!-- Media Content -->
      <div class="media-content q-px-xl q-pt-md">
        <div class="detail-grid" :class="{ 'with-cast': castMembers.length }">
          <div class="detail-main">
            <!-- Description/Overview -->
            <div v-if="mediaItem.description && !(isMusicType && [parentItem?.title, showItem?.title].includes(mediaItem.description))" class="media-description">
              <p class="text-grey-3 text-body1 line-height-lg">
                {{ mediaItem.description }}
              </p>
            </div>



            <!-- Type-specific sections -->
            <MediaChildrenSection
              :media-item="mediaItem"
              :children="children"
              :current-season="seasonGuid"
              :current-episode="availability?.target_guid"
              :grouped-tracks="groupedTracks"
              :is-show="isShow"
              :is-season="isSeason"
              :is-artist="isArtist"
              :can-import="authStore.isSuperuser"
              :is-album="isAlbum"
              :is-multi-disc="isMultiDisc"
              :active-song="activeSong"
              :can-queue="canQueue"
              @queue-track="queueMusic"
              :format-track-duration="formatTrackDuration"
              @view-child="viewChild"
              @play-episode="playEpisode"
              @play-track="playTrack"
            />

            <MediaExternalLinks :links="externalLinks" />
          </div>
          <MediaCastRow v-if="castMembers.length" :cast-members="castMembers" class="detail-cast" />
        </div>

            <!-- Similar items row (movies + shows) -->
            <SimilarMediaRow
              v-if="(isMovie || isShow) && mediaItem && mediaItem.guid"
              :item-guid="mediaItem.guid"
              :item-title="mediaItem.title"
            />

        <q-dialog v-if="showAdminTools" v-model="adminOpen">
          <q-card class="admin-sheet">
            <q-bar class="bg-dark">
              <div class="ellipsis">{{ mediaItem.title }}</div>
              <q-space />
              <q-btn v-close-popup flat round icon="mdi-close" :aria-label="$t('common.close')" />
            </q-bar>
            <q-card-section>
            <AgeRuleForm
              v-if="canRateAge"
              :key="mediaItem.guid"
              media
              :value="mediaItem.min_age"
              :save="saveMediaAge"
            />
            <MediaAdminPanel
              v-if="!isContainerType"
              :media-item="mediaItem"
              :files="files"
              :file-duration="fileDuration"
              :releases="releases"
              :downloads="downloads"
              :reprobing-files="reprobingFiles"
              :reprobing-file-id="reprobingFileId"
              :deleting-file-id="deletingFileId"
              :searching-releases="searchingReleases"
              :is-searching="isSearching"
              :downloading-release-id="downloadingReleaseId"
              :is-song="isSong"
              :is-game="isGame"
              @reprobe-all="reprobeAllFiles"
              @reprobe="reprobeFile"
              @delete-confirmed="deleteFile"
              @search="searchReleases"
              @download="downloadRelease"
              @delete-one="deleteRelease"
              @delete-all-confirmed="deleteAllReleases"
              @media-updated="loadMediaItem"
            />
            </q-card-section>
          </q-card>
        </q-dialog>
      </div>
    </div>
  </div>
</template>

<script>
import { useDetailPlayback } from 'src/features/library/details/useDetailPlayback'
import { ref, computed, watch, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useOfflineDownload } from 'src/features/downloads/useOfflineDownload'
import { useI18n } from 'vue-i18n'
import { useGameResume } from 'src/features/gaming/sessions/useGameResume'
import { Dialog, useQuasar } from 'quasar'
import { useAuthStore } from 'src/shared/session/auth'
import { useDetailMusic } from 'src/features/library/details/useDetailMusic'
import { playerTrack } from 'src/features/music/musicTracks'
import { musicDeviceName } from 'src/features/music/musicPlayback'
import MusicQueueButton from 'src/features/music/MusicQueueButton.vue'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { useMediaAdminActions } from 'src/features/admin/media/useMediaAdminActions'
import { useMediaAvailability } from 'src/features/library/details/useMediaAvailability'
import { useMediaHelpers } from 'src/features/library/details/useMediaHelpers'
import { usePageTitle } from 'src/shared/navigation/usePageTitle'
import { usePartyStore } from 'src/features/parties/party'
import { useMediaTypeFlags } from 'src/features/library/details/useMediaTypeFlags'
import { useMediaCastPlayback } from 'src/features/remote-control/useMediaCastPlayback'
import {
  getItemType,
  getTmdbImageUrl,
  getFileName,
  libraryForType,
} from 'src/shared/composables/useMediaFormatters'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { useFavorite } from 'src/features/library/useFavorite'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import { MediaTypes } from 'src/features/library/mediaApi'
import * as mediaService from 'src/features/library/mediaService'
import { logger } from 'src/shared/utils/logger'

import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import MediaLoadingState from 'src/shared/components/MediaLoadingState.vue'
import MediaErrorState from 'src/shared/components/MediaErrorState.vue'
import { getViewingHistory } from 'src/services/userMediaService'
import MediaHeroSection from 'src/features/library/details/MediaHeroSection.vue'
import PlaybackChoices from 'src/features/library/details/PlaybackChoices.vue'
import MediaReview from 'src/features/acquisition/MediaReview.vue'
import MediaFeedbackButtons from 'src/features/library/details/MediaFeedbackButtons.vue'
import MediaActionButtons from 'src/features/library/details/MediaActionButtons.vue'
import MediaMetaChips from 'src/features/library/details/MediaMetaChips.vue'
import AgeRuleForm from 'src/features/admin/access/AgeRuleForm.vue'
import MediaAdminPanel from 'src/features/admin/media/MediaAdminPanel.vue'
import SimilarMediaRow from 'src/features/library/details/SimilarMediaRow.vue'
import MediaCastRow from 'src/features/library/details/MediaCastRow.vue'
import MediaChildrenSection from 'src/features/library/details/MediaChildrenSection.vue'
import MediaExternalLinks from 'src/features/library/details/MediaExternalLinks.vue'

export default {
  name: 'MediaDetailPage',
  components: {
    ArtworkImage,
    MediaLoadingState,
    MediaErrorState,
    MediaHeroSection,
    PlaybackChoices,
    MediaReview,
    MediaActionButtons,
    MediaFeedbackButtons,
    MediaMetaChips,
    AgeRuleForm,
    MediaAdminPanel,
    SimilarMediaRow,
    MediaCastRow,
    MediaChildrenSection,
    MusicQueueButton,
    MediaExternalLinks,
  },
  setup() {
    const route = useRoute()
    const router = useRouter()
    const { t } = useI18n()

    const mediaGuidRef = computed(() => String(route.params.guid || ''))
    const playbackData = ref({})
    const {
      canDownload,
      allowed,
      status: downloadStatus,
      progress: downloadProgress,
      error: downloadError,
      busy: downloadBusy,
      start: startDownload,
      remove: removeDownload,
    } = useOfflineDownload(mediaGuidRef, { playbackData })

    const downloadLabel = computed(() => {
      if (downloadStatus.value === 'ready') return t('mediaDetail.downloadReady')
      if (downloadStatus.value === 'queued') return t('mediaDetail.downloadQueued')
      if (downloadStatus.value === 'downloading') {
        return t('mediaDetail.downloading', { percent: downloadProgress.value })
      }
      if (downloadStatus.value === 'failed') return t('mediaDetail.downloadFailed')
      return t('mediaDetail.download')
    })
    const $q = useQuasar()
    const authStore = useAuthStore()
    const remoteControlStore = useRemoteControlStore()
    const { subscribe, unsubscribe, onReconnected } = useWebSocket()
    const playbackTimers = useTimeoutRegistry()

    const {
      getPosterUrl,
      getBackdropUrl,
      formatYear,
      formatFullDate,
      formatRuntime,
      formatFileSize,
      formatDuration,
      formatGenres,
      getMediaStatus,
    } = useMediaHelpers()

    // State
    const loading = ref(true)
    const preview = ref(null)
    const error = ref(null)
    const mediaItem = ref(null)
    const parentItem = ref(null) // Season item (for episodes)
    const showItem = ref(null) // Show item (for episodes/seasons)
    const files = ref([])
    const playQuery=ref({})
    function returnToLibrary(){
      if(router.options.history.state.back?.split('?')[0]==='/search')router.back()
      else router.push(backRoute.value)
    }
    const fileDuration = computed(() => files.value[0]?.duration || 0)
    const children = ref([]) // For shows: seasons; for series: episodes
    const releases = ref([])
    const externalLinks = ref([])
    const downloads = ref([])
    const playingMedia = ref(false) // Prevent double-play
    const lastPlayed = ref(null)
    const isPlayed = ref(false)
    const togglingPlayed = ref(false)
    const loadingInstantMix = ref(false)

    // WebSocket handler for cleanup
    const websocketHandler = ref(null)
    const activeSubscriptionGuid = ref(null)

    // Monotonic token guarding loadMediaItem against out-of-order responses:
    // fast A->B navigation must not let A's slower fetch overwrite B's state.
    let currentLoadId = 0
    let musicRefreshTimer
    let musicRevision = 0

    async function refreshMusicChildren(guid, loadId) {
      const revision = ++musicRevision
      const current = () => currentLoadId === loadId && revision === musicRevision
      let updated = false
      const cached = await mediaService.loadMediaChildren(guid, true, (items) => {
        if (!current()) return
        updated = true
        children.value = items || []
      })
      if (current() && !updated) children.value = cached || []
    }

    function musicChanged(guid, loadId) {
      if (loadId !== currentLoadId || musicRefreshTimer) return
      // Coalesce a burst of committed albums, without polling during idle periods.
      musicRefreshTimer = playbackTimers.schedule(async () => {
        musicRefreshTimer = null
        if (loadId !== currentLoadId) return
        try {
          ++musicRevision
          await mediaService.invalidateChildren(guid)
          if (loadId === currentLoadId) await refreshMusicChildren(guid, loadId)
        } catch (err) {
          logger.debug('Music refresh failed', err)
        }
      }, 200)
    }

    // Media type detection + boolean flags (shared with cast/playback routing)
    const typeFlags = useMediaTypeFlags({ mediaItem, children })
    const {
      mediaType,
      isMovie,
      isShow,
      isSeason,
      isEpisode,
      isGame,
      isMusic,
      isArtist,
      isAlbum,
      isSong,
      isMusicType,
      isBook,
      isContainerType,
    } = typeFlags

    const party = usePartyStore()

    usePageTitle(() => {
      if (isSeason.value) return 'show.season'
      if (isEpisode.value) return 'show.episode'
      const item = mediaItem.value || preview.value
      const type = String(item?.media_type || item?.type || '').toUpperCase()
      if (!libraryForType(type)) return null
      if (type.startsWith('AUDIOBOOK')) return 'listPage.audiobook'
      if (type === 'AUTHORS' || type === 'AUTHOR') return 'searchResultsPage.people'
      const kind = getItemType(item)
      return 'searchResultsPage.' + (kind === 'song' ? 'track' : kind)
    })

    const showOffline = computed(() =>
      canDownload && allowed.value && (isMovie.value || isBook.value || isEpisode.value),
    )

    const heroTitle = computed(() => {
      if (isEpisode.value && showItem.value) {
        const showTitle = showItem.value.title || ''
        const sn = parentItem.value?.sequence_number ?? mediaItem.value?.season_number
        const en = mediaItem.value?.sequence_number ?? mediaItem.value?.episode_number
        const prefix = sn != null && en != null ? `S${sn}E${en}` : ''
        return prefix ? `${showTitle} · ${prefix}` : showTitle
      }
      // For seasons: show "SeriesName · SeasonTitle"
      if (isSeason.value && showItem.value) {
        return `${showItem.value.title} · ${mediaItem.value?.title || ''}`
      }
      return mediaItem.value?.title || ''
    })

    const heroPosterUrl = computed(() => {
      // For episodes/seasons: use show poster
      if ((isEpisode.value || isSeason.value) && showItem.value) {
        return getPosterUrl(showItem.value) || getPosterUrl(mediaItem.value)
      }
      // For albums: use the album cover
      if (isAlbum.value) return getPosterUrl(mediaItem.value)
      // For songs: use parent album poster
      if (isSong.value && parentItem.value) return getPosterUrl(parentItem.value)
      return getPosterUrl(mediaItem.value)
    })

    const heroBackdropUrl = computed(() => {
      // For episodes: prefer still_path, then show backdrop
      if (isEpisode.value) {
        if (mediaItem.value?.still_path) {
          return getTmdbImageUrl(mediaItem.value.still_path, 'original')
        }
        if (showItem.value) return getBackdropUrl(showItem.value)
      }
      // For seasons: use show backdrop
      if (isSeason.value && showItem.value) {
        return getBackdropUrl(showItem.value) || getBackdropUrl(mediaItem.value)
      }
      // For albums/songs: use album poster as backdrop (music rarely has separate backdrops)
      if (isAlbum.value) return getPosterUrl(mediaItem.value)
      if (isSong.value && parentItem.value) return getPosterUrl(parentItem.value)
      return getBackdropUrl(mediaItem.value)
    })

    // Cast / remote-target playback routing (shares the type flags + hero refs)
    const {
      playSelectedRemoteTarget,
      playSelectedRemoteInstantMix,
      getPlayType,
      getPlayTypeForItem,
    } = useMediaCastPlayback({
      mediaItem,
      files,
      heroTitle,
      heroPosterUrl,
      typeFlags,
      remoteControlStore,
    })

    const {
      groupedTracks, albumLength, isMultiDisc, activeSong, canQueue, playTrack, playTracks, queueMusic, formatTrackDuration,
    } = useDetailMusic({ mediaItem, parentItem, showItem, children, getPosterUrl })

    // Dynamic labels and routes based on media type
    const backRoute = computed(() => {
      // If item has a parent, navigate to the parent detail page
      if (mediaItem.value?.parent_guid) {
        return `/media/${mediaItem.value.parent_guid}`
      }

      // Navigate to the library list page by media type
      if (mediaType.value) {
        return `/${(libraryForType(mediaType.value) || mediaType.value).toLowerCase()}`
      }

      return '/'
    })

    const backLabel = computed(() => t(`${mediaType.value}.backToList`))

    const PLACEHOLDER_ICONS = {
      [MediaTypes.MOVIES]: 'mdi-movie',
      [MediaTypes.SERIES]: 'mdi-television',
      [MediaTypes.GAMES]: 'mdi-controller',
      [MediaTypes.MUSIC]: 'mdi-music',
      [MediaTypes.ALBUMS]: 'mdi-music',
      [MediaTypes.SONGS]: 'mdi-music',
      [MediaTypes.ARTISTS]: 'mdi-account-music',
      [MediaTypes.BOOKS]: 'mdi-book',
    }
    const placeholderIcon = computed(() => PLACEHOLDER_ICONS[mediaType.value] || 'mdi-file')

    const placeholderText = computed(() => t(`${mediaType.value}.noPosterAvailable`))

    const { session: gameSession, resume: resumeGame } = useGameResume(
      computed(() => isGame.value && !party.choosingGame && !remoteControlStore.hasRemoteTarget ? mediaItem.value?.guid : null),
      router,
      (key) => $q.notify({ type: 'warning', message: t(key) }),
    )

    const adminOpen = ref(false)
    const canRateAge = computed(() =>
      isGame.value || isMovie.value || isShow.value || isSeason.value || isEpisode.value,
    )
    const showAdminTools = computed(() =>
      authStore.isSuperuser && (!isContainerType.value || canRateAge.value),
    )
    async function saveMediaAge(age) {
      const guid = mediaItem.value.guid
      const saved = await mediaService.setMediaAge(guid, age)
      if (guid !== mediaItem.value?.guid) return
      mediaItem.value.min_age = saved.min_age
      mediaItem.value.content_rating = saved.content_rating
    }
    const playButtonLabel = computed(() => {
      if (gameSession.value) return t('viewingHistory.continuePlaying')
      if (isGame.value) return t('common.playGame')
      if (isBook.value) return t(mediaItem.value.is_audiobook ? 'common.listen' : 'common.read')
      if (isMusicType.value) {
        return remoteControlStore.hasRemoteTarget
          ? t('audioPlayer.listenOn', { device: musicDeviceName(remoteControlStore.targetDevice) })
          : t('common.listen')
      }
      const resume = progress.value && (isMovie.value || isEpisode.value || isShow.value || isSeason.value)
      const action = resume ? t('mediaDetail.resume') : t('common.watch')
      return episodeCode.value ? episodeCode.value + ' · ' + action : action
    })

    // Media metadata computed properties
    const mediaYear = computed(() => {
      if (!mediaItem.value) return null
      return formatYear(mediaItem.value.release_date)
    })

    const mediaStatus = computed(() => {
      if (!mediaItem.value) return null
      if (isMovie.value) return getMediaStatus(mediaItem.value.release_date)
      if (isShow.value) return mediaItem.value.status
      return null
    })

    const mediaStatusLabel = computed(() => {
      const status = mediaStatus.value
      if (!status) return null
      return t(`status.${status}`)
    })

    const STATUS_COLORS = {
      released: 'positive',
      'Returning Series': 'positive',
      Ended: 'negative',
    }
    const mediaStatusColor = computed(
      () => STATUS_COLORS[mediaStatus.value] || (mediaStatus.value ? 'orange' : 'grey'),
    )

    const hasPlayableContent = computed(() => {
      if (downloadStatus.value === 'ready') return true
      if (availability.value?.status === 'request') return false
      // Games always playable via Coordinator cloud streaming
      if (isGame.value) return true
      // Use availability endpoint result when available
      if (availability.value) {
        return (
          availability.value.status === 'available' ||
          availability.value.status === 'downloadable' ||
          availability.value.status === 'downloading' ||
          availability.value.status === 'searching'
        )
      }
      // Fallback: check local data (before availability loads)
      if (files.value.length > 0 || releases.value.length > 0) return true
      return false
    })

    const isUnavailable = computed(() => {
      return !gameSession.value && availability.value?.status === 'unavailable'
    })

    const isSearching = computed(() => {
      return availability.value?.status === 'searching'
    })

    // Cast members (actors and crew)
    const castMembers = computed(() => {
      if (!mediaItem.value?.cast) return []
      return mediaItem.value.cast
    })

    const {
      availability,
      refreshAvailability,
      toggleWatch,
      clearAvailabilityTimers,
      unsubscribeAvailabilityTarget,
    } = useMediaAvailability({
      mediaItem,
      subscribe,
      unsubscribe,
      getWebSocketHandler: () => websocketHandler.value,
      onWatchError: (status) => $q.notify({
        type: 'warning',
        message: t(status === 429 ? 'acquisition.watchLimit' : 'common.actionFailed'),
      }),
    })

    const { episode, seasonGuid, episodeCode, progress } = useDetailPlayback({
      mediaItem, isShow, isSeason, children, availability, playbackData, files, playQuery,
    })

    const {
      refreshingMetadata,
      searchingReleases,
      reprobingFiles,
      reprobingFileId,
      deletingFileId,
      downloadingReleaseId,
      loadReleasesData,
      loadDownloadsData,
      handleFilesUpdated,
      searchReleases,
      downloadRelease,
      deleteRelease,
      deleteAllReleases,
      reprobeFile,
      reprobeAllFiles,
      deleteFile,
      refreshMetadata,
      ensureDiscography,
      reloadArtist,
      clearAdminTimers,
    } = useMediaAdminActions({
      mediaItem,
      files,
      releases,
      downloads,
      loadMediaItem,
      isSuperuser: computed(() => authStore.isSuperuser),
      onDiscographyRefresh: (ok) => $q.notify({
        type: ok ? 'positive' : 'warning',
        message: t(ok ? 'artist.updated' : 'artist.refreshFailed'),
      }),
    })

    // Load media item with all related data
    async function loadMediaItem() {
      const guid = route.params.guid
      if (!guid) {
        error.value = t('common.noIdProvided')
        return
      }

      // Claim this invocation's token; any later loadMediaItem() supersedes it.
      playbackTimers.clear(musicRefreshTimer)
      musicRefreshTimer = null
      const loadId = ++currentLoadId
      preview.value = null
      const isStale = () => loadId !== currentLoadId

      loading.value = true
      error.value = null
      children.value = []
      parentItem.value = null
      showItem.value = null
      clearAdminTimers()
      clearAvailabilityTimers()
      if (activeSubscriptionGuid.value && websocketHandler.value) {
        unsubscribeAvailabilityTarget(activeSubscriptionGuid.value)
        unsubscribe('media_item', activeSubscriptionGuid.value, websocketHandler.value)
        activeSubscriptionGuid.value = null
        websocketHandler.value = null
      }

      availability.value = null
      adminOpen.value = false
      try {
        // Subscribe to WebSocket events BEFORE fetching, so we don't miss
        // events triggered by the fetch (e.g. background release search)
        websocketHandler.value = async (event, data) => {
          if (isStale()) return
          logger.debug('[MediaDetail] WebSocket event:', event, data)
          if (event === 'children_updated') {
            if (typeof data?.discography_updated === 'boolean' && mediaItem.value?.guid === guid)
              return reloadArtist(data.discography_updated)
            musicChanged(guid, loadId)
          } else if (event === 'releases_updated') {
            handleReleasesUpdated(data)
            refreshAvailability()
          } else if (event === 'files_updated' || event === 'media_available') {
            handleFilesUpdated(data)
            refreshAvailability()
          } else if (event === 'download_updated') {
            loadDownloadsData()
            refreshAvailability()
          }
        }

        subscribe('media_item', guid, websocketHandler.value)
        activeSubscriptionGuid.value = String(guid)
        logger.debug('[MediaDetail] Subscribed to media_item:', guid)

        // Load media item with files and releases
        const data = await mediaService.loadMediaItem(guid, {
          onPreview: (item) => {
            if (!isStale() && item?.guid === guid) preview.value = item
          },
          load_files: true,
          load_releases: true,
          load_external_ids: true,
        })
        // A newer navigation started while this fetch was in flight; drop it so
        // its data can't overwrite the item the URL now points at.
        if (isStale()) return

        mediaItem.value = data
        lastPlayed.value = null
        if (isGame.value) {
          getViewingHistory({ content_guid: guid, per_page: 1 })
            .then(({ items }) => {
              const date = items?.[0]?.last_watched_at
              if (!isStale() && date) lastPlayed.value = new Date(date).toLocaleDateString()
            })
            .catch((e) => logger.debug('Game history unavailable', e))
        }
        playbackData.value = {}
        isPlayed.value = isFavorited.value = favoriteMonitored.value = false
        playQuery.value={}
        files.value = data.files || []
        releases.value = data.releases || []
        externalLinks.value = data.external_links || []

        // Shows contain seasons; explicit SEASONS items contain episodes.
        // Older databases represented both levels as SHOWS, hence the fallback.
        if (data.media_type === 'SHOWS' || data.media_type === 'SEASONS') {
          const childrenData = await mediaService.loadMediaChildren(guid, true)
          if (isStale()) return
          children.value = childrenData || []
          logger.debug(
            'Loaded children:',
            children.value.length,
            'for',
            data.parent_guid ? 'season' : 'show',
          )
        }

        // For artists, load albums; for albums, load tracks
        if (data.media_type === 'ARTISTS' || data.media_type === 'ALBUMS') {
          void ensureDiscography()
          await refreshMusicChildren(guid, loadId)
          if (isStale()) return
        }

        // For episodes/seasons: load parent hierarchy
        if (data.parent_guid) {
          try {
            const parent = await mediaService.loadMediaItem(data.parent_guid, {
              load_files: false,
              load_releases: false,
              load_external_ids: false,
            })
            if (isStale()) return
            parentItem.value = parent
            // If parent itself has a parent (episode -> season -> show)
            if (parent.parent_guid) {
              const show = await mediaService.loadMediaItem(parent.parent_guid, {
                load_files: false,
                load_releases: false,
                load_external_ids: false,
              })
              if (isStale()) return
              showItem.value = show
            } else {
              // parent IS the show
              showItem.value = parent
            }
          } catch (e) {
            logger.warn('[MediaDetail] Could not load parent hierarchy:', e)
          }
        }

        // Fetch availability (triggers auto-search, determines playability)
        await refreshAvailability()
        if (isStale()) return

        await loadUserDataStatus()
        if (isStale()) return

        // Load downloads for admin
        await loadDownloadsData()
      } catch (err) {
        if (isStale()) return
        logger.error('Error loading media item:', err)
        error.value = t('common.failedToLoadDetails')
      } finally {
        // Only the most recent invocation owns the shared loading flag.
        if (!isStale()) loading.value = false
      }
    }

    // Play media
    async function playMedia(newSession = false) {
      if (!mediaItem.value) return

      // Prevent double-execution
      if (playingMedia.value) {
        logger.warn('playMedia already in progress, ignoring duplicate call')
        return
      }

      playingMedia.value = true

      try {
        if (isGame.value) {
          const target = party.selectGame(mediaItem.value)
          if (target) return await router.push(target)
          if (!newSession && await resumeGame()) return
        }

        // For shows and seasons, use availability target
        if ((isShow.value || isSeason.value) && availability.value?.target_guid) {
          if (await playSelectedRemoteTarget(availability.value.target_guid, 'episode')) {
            return
          }
          router.push(`/play/${availability.value.target_guid}?type=episode`)
          return
        }

        if (isMusicType.value) {
          await playTrack()
          return
        }

        // Check if only low-quality releases are available and warn the user
        const hasReleases = releases.value.length > 0
        const allLowQuality =
          hasReleases && releases.value.every((r) => r.release_metadata?.is_low_quality === true)

        if (allLowQuality) {
          const proceed = await new Promise((resolve) => {
            Dialog.create({
              title: t('common.lowQualityWarningTitle'),
              message: t('common.lowQualityWarningMessage'),
              cancel: true,
              persistent: true,
              ok: { label: t('common.playAnyway'), color: 'warning' },
            })
              .onOk(() => resolve(true))
              .onCancel(() => resolve(false))
          })
          if (!proceed) return
        }

        // Navigate directly to play page - PlayPage handles all states (streaming, downloading, etc.)
        if (await playSelectedRemoteTarget(mediaItem.value.guid, getPlayType())) {
          return
        }
        router.push({path:`/play/${mediaItem.value.guid}`,query:{type:getPlayType(),...playQuery.value}})
      } catch (err) {
        logger.error('Error starting playback:', err)
      } finally {
        // Reset flag after a short delay to allow navigation
        playbackTimers.schedule(() => {
          playingMedia.value = false
        }, 1000)
      }
    }

    // View child item (season for shows, episode for seasons, album for artists, song for albums)
    let resolvingChild = false
    async function viewChild(child) {
      if (!child || !mediaItem.value || resolvingChild) return
      if (child.guid) return router.push('/media/' + child.guid)
      if (!authStore.isSuperuser || !(child.musicbrainz_id || child.spotify_id)) return
      const parent = mediaItem.value.guid
      resolvingChild = true
      try {
        const guid = await mediaService.resolveMediaSelection(child)
        if (guid && mediaItem.value?.guid === parent && route.params.guid === parent)
          await router.push('/media/' + guid)
      } catch {
        $q.notify({ type: 'negative', message: t('searchResultsPage.importFailed') })
      } finally {
        resolvingChild = false
      }
    }

    async function playInstantMix() {
      if (!mediaItem.value?.guid || isContainerType.value) return
      loadingInstantMix.value = true
      try {
        const data = await mediaService.getInstantMix(mediaItem.value.guid)
        const items = data?.items || []
        if (items.length === 0) return
        const itemIds = items.map((item) => item.guid).filter(Boolean)

        if (isMusicType.value) {
          await playTracks(items.map((item) => playerTrack(item, { getPosterUrl })))
          return
        }
        if (await playSelectedRemoteInstantMix(itemIds)) return

        const first = items[0]
        if (first?.guid) {
          router.push(`/play/${first.guid}?type=${getPlayTypeForItem(first)}`)
        }
      } catch (err) {
        logger.error('Error starting instant mix:', err)
      } finally {
        loadingInstantMix.value = false
      }
    }


    // Play episode directly
    async function playEpisode(episode) {
      if (!episode) return

      try {
        if (await playSelectedRemoteTarget(episode.guid, 'episode')) {
          return
        }
        // Navigate directly to play page - PlayPage handles all states (streaming, downloading, etc.)
        router.push(`/play/${episode.guid}?type=episode`)
      } catch (err) {
        logger.error('Error starting episode playback:', err)
      }
    }

    // Add to list
    async function addToList() {
      if (!mediaItem.value) return
      const { default: AddToListDialog } = await import('src/features/library/lists/AddToListDialog.vue')
      $q.dialog({
        component: AddToListDialog,
        componentProps: {
          mediaTitle: mediaItem.value.title || '',
          mediaGuid: mediaItem.value.guid,
          mediaType: mediaItem.value.media_type,
        },
      }).onOk(() => {})
    }

    // Resolve the GUID and type prefix to use for favoriting.
    // Seasons and episodes always favorite their top-level show.
    function getFavoriteTarget() {
      if (isSeason.value || isEpisode.value) {
        // Walk up to the show: prefer loaded showItem, fall back to parent_guid.
        const showGuid =
          showItem.value?.guid || (isSeason.value ? mediaItem.value?.parent_guid : null)
        return { typePrefix: 'shows', guid: showGuid || mediaItem.value?.guid }
      }
      return {
        typePrefix: libraryForType(mediaType.value)?.toLowerCase(),
        guid: mediaItem.value?.guid,
      }
    }

    const {
      isFavorited,
      monitored: favoriteMonitored,
      toggling: togglingFavorite,
      toggle: toggleFavorite,
    } = useFavorite(getFavoriteTarget)

    const feedbackSupported = computed(() => Boolean(libraryForType(mediaType.value)))

    async function loadUserDataStatus() {
      const guid = mediaItem.value?.guid
      if (!guid) return
      try {
        const data = await mediaService.getMediaUserData(guid)
        if (mediaItem.value?.guid !== guid) return
        playbackData.value = data
        isFavorited.value = data.is_favorite
        favoriteMonitored.value = data.favorite_monitored
        isPlayed.value = data.is_played
      } catch (err) {
        logger.debug('[MediaDetail] Could not load user data:', err)
      }
    }

    async function togglePlayed() {
      if (!mediaItem.value?.guid || isContainerType.value) return
      togglingPlayed.value = true
      try {
        const data = await mediaService.setMediaPlayed(mediaItem.value.guid, isPlayed.value)
        isPlayed.value = Boolean(data?.is_played)
      } catch (err) {
        logger.error('Error toggling played state:', err)
        $q.notify({ type: 'negative', message: t('common.actionFailed') })
      } finally {
        togglingPlayed.value = false
      }
    }


    // WebSocket event handlers
    function handleReleasesUpdated(data) {
      logger.debug('[MediaDetail] Releases updated:', data)

      // Reload releases
      if (mediaItem.value) {
        loadReleasesData()
        loadDownloadsData()
      }
    }

    // Re-fetch availability + files after WS reconnects so events missed
    // during the disconnect gap don't leave this page showing stale state.
    const stopReconnectListener = onReconnected(() => {
      if ((isArtist.value || isAlbum.value) && activeSubscriptionGuid.value) {
        musicChanged(activeSubscriptionGuid.value, currentLoadId)
        if (isArtist.value) void reloadArtist()
      }
      if (mediaItem.value) {
        refreshAvailability()
      }
    })

    // Cleanup on unmount
    onUnmounted(() => {
      currentLoadId++
      playbackTimers.clear(musicRefreshTimer)
      musicRefreshTimer = null
      stopReconnectListener()
      if (activeSubscriptionGuid.value && websocketHandler.value) {
        unsubscribeAvailabilityTarget(activeSubscriptionGuid.value)
        unsubscribe('media_item', activeSubscriptionGuid.value, websocketHandler.value)
        logger.debug('[MediaDetail] Unsubscribed from media_item:', activeSubscriptionGuid.value)
      }
    })

    // Watch route changes to reload
    watch(
      () => route.params.guid,
      (newGuid) => {
        if (newGuid) {
          loadMediaItem()
        }
      },
      { immediate: true },
    )

    return {
      loading,
      preview,
      error,
      mediaItem,
      files,
      episode, seasonGuid, progress, adminOpen,
      canRateAge, showAdminTools, saveMediaAge,
      fileDuration, playbackData, playQuery,returnToLibrary,
      children,
      releases,
      externalLinks,
      feedbackSupported,
      lastPlayed,
      gameSession,
      playingMedia,
      isPlayed,
      togglingPlayed,
      loadingInstantMix,
      isFavorited,
      favoriteMonitored,
      togglingFavorite,
      refreshingMetadata,
      searchingReleases,
      authStore,
      mediaType,
      isMovie,
      isShow,
      isSeason,
      isEpisode,
      isGame,
      isMusic,
      isArtist,
      isAlbum,
      isSong,
      isMusicType,
      isBook,
      isContainerType,
      parentItem,
      showItem,
      heroTitle,
      heroPosterUrl,
      heroBackdropUrl,
      backRoute,
      backLabel,
      placeholderIcon,
      placeholderText,
      playButtonLabel,
      // Offline copy (Android): the composable's refs and actions, returned so the template
      // can reach them. `setup()` here is the Options API's, not `<script setup>`.
      showOffline,
      downloadStatus,
      downloadProgress,
      downloadError,
      downloadBusy,
      downloadLabel,
      startDownload,
      removeDownload,
      mediaYear,
      mediaStatus,
      mediaStatusLabel,
      mediaStatusColor,
      hasPlayableContent,
      isUnavailable,
      isSearching,
      availability,
      toggleWatch,
      castMembers,
      getItemType,
      getPosterUrl,
      getBackdropUrl,
      formatYear,
      formatFullDate,
      formatRuntime,
      formatFileSize,
      formatDuration,
      formatGenres,
      getFileName,
      downloads,
      reprobingFiles,
      reprobingFileId,
      deletingFileId,
      downloadingReleaseId,
      playMedia,
      playEpisode,
      viewChild,
      playTrack,
      searchReleases,
      downloadRelease,
      deleteRelease,
      deleteAllReleases,
      loadDownloadsData,
      reprobeFile,
      reprobeAllFiles,
      deleteFile,
      refreshMetadata,
      addToList,
      toggleFavorite,
      togglePlayed,
      playInstantMix,
      formatTrackDuration,
      groupedTracks,
      albumLength,
      isMultiDisc,
      activeSong,
      canQueue,
      queueMusic,
      getTmdbImageUrl,
    }
  },
}
</script>

<style lang="scss" scoped>
.record-credit {
  display:flex;
  align-items:center;
  flex-wrap:wrap;
  column-gap:10px;
  margin-bottom:8px;
  color:#e4e9f4;
  font-weight:550;
  span { text-transform:uppercase; font-size:11px; font-weight:700; letter-spacing:.12em; color:#bcd2ef; }
  a {
    text-decoration:none;
    color:inherit;
    overflow-wrap:anywhere;
    &:hover,&:focus-visible { text-decoration:underline; }
    + a::before { content:'·'; margin-right:10px; }
  }
}

.language-flags {
  display: inline-flex;
  gap: 4px;
  align-items: center;
}
.lang-flag {
  font-size: 1.2rem;
  cursor: default;
}
.blacklisted-row {
  opacity: 0.6;
}
.media-detail-page {
  min-height: 100vh;
  background: $dark;
}

.admin-sheet { width: 1400px; max-width: 95vw; }
.admin-sheet .q-bar { position: sticky; top: 0; z-index: 3; min-height: 48px; }
.resume-line {
  display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin:0 0 14px;
  color:#d5dce7; font-size:14px;
  strong { font-size:16px; color:white; }
  .q-linear-progress { width:clamp(90px,12vw,180px); }
}
.detail-main { min-width:0; }
@media (min-width:1100px) {
  .detail-grid.with-cast {
    display: grid;
    grid-template-columns: minmax(0, 1fr) clamp(270px, 22vw, 350px);
    gap: min(5vw, 88px);
  }
}
.media-content {
  max-width: min(1740px, var(--library-width));
  padding-inline: var(--library-gutter);
  margin: 0 auto;
}

.media-description {
  max-width: 76ch;
  text-wrap: pretty;
  .line-height-lg {
    line-height: 1.8;
  }
}

@media (max-width: 768px) {
  .media-description {
    h5 {
      font-size: 1.2rem;
      font-weight: 600;
      margin-bottom: 6px;
    }
    .line-height-lg {
      line-height: 1.55;
    }
  }
}


.meta-item {
  margin-bottom: 1rem;

  &:last-child {
    margin-bottom: 0;
  }
}
</style>
