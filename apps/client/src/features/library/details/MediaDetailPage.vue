<template>
  <q-page class="media-detail-page">
    <!-- Loading Indicator -->
    <div v-if="loading && preview" class="media-detail-content" aria-busy="true">
      <MediaHeroSection
        :media="preview"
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
        :media="mediaItem"
        :backdrop-url="heroBackdropUrl"
        :game-preview="gamePreview"
        :video="isMovie || isShow || isEpisode || isSeason"
        :poster-url="heroPosterUrl"
        :season-show="isSeason ? showItem : null"
        :title="heroTitle"
        :game="isGame"
        :music="isMusicType"
        :height="isMusicType ? 'auto' : undefined"
        :logo-path="!isSeason && !isEpisode ? mediaItem.extra_data?.logo_path : null"
        :original-title="isEpisode || isSong ? mediaItem.title : mediaItem.original_title"
        :tagline="mediaItem.tagline"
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
            <span>{{
              $t(
                isArtist
                  ? 'audioPlayer.artistType'
                  : isAlbum
                    ? 'audioPlayer.albumType'
                    : 'audioPlayer.trackType',
              )
            }}</span>
            <router-link
              v-if="isSong && showItem && showItem.guid !== parentItem?.guid"
              :to="'/media/' + showItem.guid"
              >{{ showItem.title }}</router-link
            >
            <router-link v-if="parentItem" :to="'/media/' + parentItem.guid">{{
              parentItem.title
            }}</router-link>
          </div>
        </template>

        <template #meta-chips="{ hasPoster }">
          <MediaMetaChips
            :year="mediaYear"
            :status="isMovie && mediaStatus === 'released' ? null : mediaStatus"
            :status-label="mediaStatusLabel"
            :status-color="mediaStatusColor"
            :content-rating="hasPoster ? null : mediaItem.content_rating"
            :min-age="hasPoster ? null : mediaItem.min_age"
            chip-size="sm"
          >
            <template #custom-chips>
              <q-chip
                v-if="isGame && availability?.status === 'available'"
                icon="mdi-check"
                color="positive"
                text-color="white"
                size="sm"
                >{{ $t('playPage.gameInstalled') }}</q-chip
              >
              <q-chip v-if="isGame && availability?.status === 'downloadable'" size="sm">{{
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
                :label="
                  [$t('audioPlayer.trackCount', children.length), albumLength]
                    .filter(Boolean)
                    .join(' · ')
                "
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
          <div
            v-if="
              (episode || progress) &&
              !isUnavailable &&
              (isMovie || isEpisode || isShow || isSeason)
            "
            class="resume-line"
          >
            <strong v-if="episode">{{ episode.title }}</strong>
            <template v-if="progress?.ratio">
              <q-linear-progress
                rounded
                size="5px"
                :value="progress.ratio"
                color="primary"
                track-color="grey-6"
              />
              <span>{{ $t('mediaDetail.remainingMinutes', { count: progress.minutes }) }}</span>
            </template>
          </div>
          <div v-if="gameDownloading" class="q-mb-md" role="status">
            <div class="q-mb-xs">
              {{ $t('mediaDetail.downloading', { percent: gameProgress }) }}
            </div>
            <q-linear-progress
              rounded
              size="5px"
              :value="gameProgress / 100"
              :indeterminate="!gameProgress"
            />
          </div>
          <GameInstallationStatus
            v-if="
              isGame && availability?.installation && availability.installation.state !== 'none'
            "
            :key="mediaItem.guid"
            :guid="mediaItem.guid"
            :summary="availability.installation"
            :admin="showAdminTools"
            @manage="adminOpen = true"
          />
          <p
            v-else-if="isGame && availability?.status === 'setup_required'"
            class="text-body2 q-mb-sm"
          >
            {{ $t('playPage.gameSetupRequired') }}
          </p>
          <GameVersionSelect
            v-if="
              isGame &&
              (availability?.status === 'available' || mediaItem.game_editions?.length > 1)
            "
            :key="mediaItem.guid + ':' + (availability?.status === 'available')"
            :game-id="mediaItem.guid"
            :editions="mediaItem.game_editions"
            :installed="availability?.status === 'available'"
            @edition="selectEdition"
            @saving="savingRom = $event"
          />
          <MediaActionButtons
            :show-play="!!accessAction || hasPlayableContent || isUnavailable"
            :show-add-to-list="true"
            :show-favorite="feedbackSupported"
            :show-played="!isGame && !isContainerType && !isUnavailable"
            :show-instant-mix="
              !accessAction && !isGame && !isMusicType && !isContainerType && !isUnavailable
            "
            :show-refresh-metadata="authStore.isSuperuser"
            :show-admin="showAdminTools"
            :show-history="authStore.isSuperuser"
            @history="historyOpen = true"
            @admin="adminOpen = true"
            :is-favorited="isFavorited"
            :monitored="favoriteMonitored"
            :is-played="isPlayed"
            :favorite-loading="togglingFavorite"
            :played-loading="togglingPlayed"
            :instant-mix-loading="loadingInstantMix"
            :refresh-metadata-loading="refreshingMetadata"
            :play-disabled="accessAction?.disabled"
            :play-loading="
              requesting || savingRom || isSearching || ((isGame || isMusicType) && playingMedia)
            "
            :play-label="
              accessAction
                ? accessAction.label
                : isUnavailable
                  ? availability?.is_watched
                    ? $t('mediaDetail.watching')
                    : $t('mediaDetail.notifyWhenAvailable')
                  : playButtonLabel
            "
            :play-icon="
              accessAction
                ? accessAction.icon
                : isUnavailable
                  ? availability?.is_watched
                    ? 'mdi-bell-check'
                    : 'mdi-bell-outline'
                  : isGame && availability?.status === 'downloadable'
                    ? 'mdi-download'
                    : 'mdi-play'
            "
            :play-color="
              accessAction
                ? 'primary'
                : isUnavailable
                  ? availability?.is_watched
                    ? 'positive'
                    : 'grey-7'
                  : 'primary'
            "
            :play-outline="!accessAction && isUnavailable && !availability?.is_watched"
            @play="activatePlay(isUnavailable ? toggleWatch : playMedia)"
            @add-to-list="addToList"
            @toggle-favorite="toggleFavorite"
            @toggle-played="togglePlayed"
            @instant-mix="playInstantMix"
            @refresh-metadata="refreshMetadata()"
          >
            <template #feedback>
              <RecommendationOptOut
                v-if="mediaItem.guid && feedbackSupported"
                :key="mediaItem.guid"
                :guid="mediaItem.guid"
                :user-data="playbackData"
                @changed="playbackData = { ...playbackData, ...$event }"
              />
            </template>
            <template #custom-actions>
              <MediaTrailers
                v-if="(isMovie || isShow || isEpisode) && mediaItem.guid && !accessAction"
                :key="mediaItem.guid"
                :item-guid="mediaItem.guid"
              />
              <GameSavesButton
                v-if="isGame && mediaItem.guid && availability?.status === 'available'"
                :key="mediaItem.guid"
                :guid="mediaItem.guid"
                :title="mediaItem.title"
                :disabled="savingRom"
              />
              <q-btn
                v-if="(isArtist || isSong) && mediaItem.guid"
                outline
                color="grey-7"
                icon="mdi-radio-tower"
                size="md"
                :aria-label="$t('audioPlayer.mix.radio')"
                @click="openMusicMix('radio', mediaItem.guid)"
              >
                <q-tooltip>{{ $t('audioPlayer.mix.radio') }}</q-tooltip>
              </q-btn>
              <MusicDownloadButton
                v-if="isAlbum && mediaItem.guid && !accessAction"
                :key="mediaItem.guid"
                kind="album"
                :guid="mediaItem.guid"
                :title="mediaItem.title"
                :prepare="offlineAlbum"
              />
              <MusicQueueButton
                v-if="canQueue && isMusicType && !isUnavailable && !accessAction"
                @queue="queueMusic"
              />
              <q-btn
                v-if="showOffline && (!accessAction || downloadStatus === 'ready')"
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
                v-if="gameSession && !availability?.access"
                outline
                icon="mdi-plus"
                :label="$t('viewingHistory.newGameSession')"
                :disable="playingMedia || savingRom"
                @click="playMedia(true)"
              />
            </template>
          </MediaActionButtons>
          <div v-if="showOffline && downloadError" class="text-negative text-caption" role="alert">
            {{ downloadError }}
          </div>
          <PlaybackChoices
            v-if="(isMovie || isEpisode) && !isUnavailable && !accessAction"
            :key="mediaItem.guid"
            :files="files"
            :runtime="mediaItem.runtime"
            :user-data="playbackData"
            @change="playQuery = $event"
          />
        </template>
      </MediaHeroSection>

      <!-- Media Content -->
      <div class="media-content q-px-xl q-pt-md">
        <div class="detail-grid" :class="{ 'with-cast': castMembers.length }">
          <div class="detail-main">
            <!-- Description/Overview -->
            <div
              v-if="
                mediaItem.description &&
                !(
                  isMusicType &&
                  [parentItem?.title, showItem?.title].includes(mediaItem.description)
                )
              "
              class="media-description"
            >
              <p class="text-grey-3 text-body1 line-height-lg">
                {{ mediaItem.description }}
              </p>
              <ArtistBiographySource v-if="isArtist" :artist="mediaItem" />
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

        <RelatedMediaRows
          v-if="
            mediaItem?.guid && (isMovie || isShow || (isGame && !mediaItem.extra_data?.launcher))
          "
          :item-guid="mediaItem.guid"
          :item-title="mediaItem.title"
          :load-collection="isMovie && mediaItem.extra_data?.belongs_to_collection !== null"
          @open-part="viewChild"
        />

        <q-dialog v-if="authStore.isSuperuser" v-model="historyOpen">
          <MediaFileHistory :key="mediaItem.guid" :item="mediaItem" @restored="loadMediaItem" />
        </q-dialog>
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
              <MediaProviderRepairPanel
                :key="mediaItem.guid"
                :media-item="mediaItem"
                :is-game="isGame"
                :is-song="isSong"
                @media-updated="reloadMetadata()"
              />
              <DescriptionJobs :item="mediaItem.guid" />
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
  </q-page>
</template>

<script>
import { useDetailPlayback } from 'src/features/library/details/useDetailPlayback'
import { ref, computed, watch, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { readDownloadProgress } from 'src/features/downloads/downloadPhase'
import { useOfflineDownload } from 'src/features/downloads/useOfflineDownload'
import { useI18n } from 'vue-i18n'
import GameInstallationStatus from 'src/features/gaming/sessions/GameInstallationStatus.vue'
import GameSavesButton from 'src/features/gaming/sessions/GameSavesButton.vue'
import GameVersionSelect from 'src/features/gaming/sessions/GameVersionSelect.vue'
import { useGameResume } from 'src/features/gaming/sessions/useGameResume'
import { Dialog, useQuasar } from 'quasar'
import { useAuthStore } from 'src/shared/session/auth'
import { useDetailMusic } from 'src/features/library/details/useDetailMusic'
import { openMusicMix } from 'src/features/music/musicPlayback'
import { musicDeviceName } from 'src/features/music/musicPlayback'
import MusicDownloadButton from 'src/features/music/MusicDownloadButton.vue'
import MusicQueueButton from 'src/features/music/MusicQueueButton.vue'
import { useRemoteControlStore } from 'src/features/remote-control/remoteControl'
import { useDetailData } from './useDetailData'
import { usePlaybackAccess } from 'src/features/acquisition/usePlaybackAccess'
import { useMediaHelpers } from 'src/features/library/details/useMediaHelpers'
import { usePageTitle } from 'src/shared/navigation/usePageTitle'
import { usePartyStore } from 'src/features/parties/party'
import { useMediaCastPlayback } from 'src/features/remote-control/useMediaCastPlayback'
import {
  getItemType,
  getTmdbImageUrl,
  getFileName,
  libraryForType,
} from 'src/shared/composables/useMediaFormatters'
import { useTimeoutRegistry } from 'src/shared/composables/useTimeoutRegistry'
import * as mediaService from 'src/features/library/mediaService'
import { logger } from 'src/shared/utils/logger'

import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import MediaLoadingState from 'src/shared/components/MediaLoadingState.vue'
import MediaErrorState from 'src/shared/components/MediaErrorState.vue'
import MediaHeroSection from 'src/features/library/details/MediaHeroSection.vue'
import PlaybackChoices from 'src/features/library/details/PlaybackChoices.vue'
import MediaReview from 'src/features/acquisition/MediaReview.vue'
import RecommendationOptOut from 'src/features/library/details/RecommendationOptOut.vue'
import MediaActionButtons from 'src/features/library/details/MediaActionButtons.vue'
import MediaMetaChips from 'src/features/library/details/MediaMetaChips.vue'
import AgeRuleForm from 'src/features/admin/access/AgeRuleForm.vue'
import MediaProviderRepairPanel from 'src/features/admin/media/MediaProviderRepairPanel.vue'
import MediaAdminPanel from 'src/features/admin/media/MediaAdminPanel.vue'
import RelatedMediaRows from 'src/features/library/details/RelatedMediaRows.vue'
import MediaCastRow from 'src/features/library/details/MediaCastRow.vue'
import ArtistBiographySource from 'src/features/music/ArtistBiographySource.vue'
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
    DescriptionJobs: defineAsyncComponent(
      () => import('src/features/admin/configuration/DescriptionJobs.vue'),
    ),
    MediaFileHistory: defineAsyncComponent(
      () => import('src/features/acquisition/MediaFileHistory.vue'),
    ),
    MediaActionButtons,
    GameInstallationStatus,
    GameVersionSelect,
    GameSavesButton,
    RecommendationOptOut,
    MediaMetaChips,
    AgeRuleForm,
    MediaAdminPanel,
    MediaProviderRepairPanel,
    RelatedMediaRows,
    MediaCastRow,
    MediaChildrenSection,
    ArtistBiographySource,
    MusicQueueButton,
    MusicDownloadButton,
    MediaExternalLinks,
    MediaTrailers: defineAsyncComponent(() => import('./MediaTrailers.vue')),
  },
  setup() {
    const route = useRoute()
    const router = useRouter()
    const { t } = useI18n()

    const mediaGuidRef = computed(() => String(route.params.guid || ''))
    function selectEdition(guid) {
      // The selected game keeps its own launch and save identity. Returning
      // from the player must not swap an explicitly chosen edition.
      return router.replace({ path: '/media/' + guid, query: { edition: guid } })
    }
    const $q = useQuasar()
    const authStore = useAuthStore()
    const remoteControlStore = useRemoteControlStore()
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

    const {
      loading,
      preview,
      errorKey,
      mediaItem,
      parentItem,
      showItem,
      files,
      releases,
      externalLinks,
      downloads,
      children,
      typeFlags,
      userState,
      admin,
      loadMediaItem,
      availability,
      refreshAvailability,
      toggleWatch,
    } = useDetailData(mediaGuidRef, {
      selectDefault: (guid) => route.query.edition !== mediaGuidRef.value && selectEdition(guid),
      isSuperuser: computed(() => authStore.isSuperuser),
      onWatchError: (status) =>
        $q.notify({
          type: 'warning',
          message: t(status === 429 ? 'acquisition.watchLimit' : 'common.actionFailed'),
        }),
      onMetadataRefresh: (ok, reason) => {
        const artist = mediaItem.value?.media_type === 'ARTISTS'
        const success = artist ? 'artist.updated' : 'metadataEditor.updated'
        const failure = artist ? 'artist.refreshFailed' : 'mediaDetail.failedToRefreshMetadata'
        $q.notify({
          type: ok ? 'positive' : 'warning',
          message: t(
            reason === 'translation' ? 'metadataEditor.translationFailed' : ok ? success : failure,
          ),
        })
      },
    })
    const error = computed(() => (errorKey.value ? t(errorKey.value) : null))
    const playQuery = ref({})
    const adminOpen = ref(false)
    const historyOpen = ref(false)
    const playingMedia = ref(false)
    const savingRom = ref(false)
    const loadingInstantMix = ref(false)
    watch(loading, (busy) => {
      if (!busy) return
      playQuery.value = {}
      adminOpen.value = false
      historyOpen.value = false
    })

    function returnToLibrary() {
      if (router.options.history.state.back?.split('?')[0] === '/search') router.back()
      else router.push(backRoute.value)
    }
    const fileDuration = computed(() => files.value[0]?.duration || 0)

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

    const {
      refreshingMetadata,
      reloadMetadata,
      searchingReleases,
      reprobingFiles,
      reprobingFileId,
      deletingFileId,
      downloadingReleaseId,
      searchReleases,
      downloadRelease,
      deleteRelease,
      deleteAllReleases,
      reprobeFile,
      reprobeAllFiles,
      deleteFile,
      refreshMetadata,
    } = admin

    const { data: playbackData, isPlayed, lastPlayed, togglingPlayed } = userState
    const {
      isFavorited,
      monitored: favoriteMonitored,
      toggling: togglingFavorite,
      toggle: toggleFavorite,
    } = userState.favorite
    const feedbackSupported = computed(() => Boolean(libraryForType(mediaType.value)))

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

    const showOffline = computed(
      () =>
        canDownload &&
        allowed.value &&
        (isMovie.value ||
          isBook.value ||
          isEpisode.value ||
          (isSong.value && (files.value.length > 0 || availability.value?.status === 'available'))),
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
      groupedTracks,
      offlineAlbum,
      albumLength,
      isMultiDisc,
      activeSong,
      canQueue,
      playTrack,
      queueMusic,
      formatTrackDuration,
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

    const {
      session: gameSession,
      preview: gamePreview,
      resume: resumeGame,
    } = useGameResume(
      computed(() => (isGame.value ? mediaItem.value?.guid : null)),
      router,
      (key) => $q.notify({ type: 'warning', message: t(key) }),
      () => !party.choosingGame && !remoteControlStore.hasRemoteTarget,
    )

    const canRateAge = computed(
      () => isGame.value || isMovie.value || isShow.value || isSeason.value || isEpisode.value,
    )
    const showAdminTools = computed(() => authStore.isSuperuser)
    async function saveMediaAge(age) {
      const guid = mediaItem.value.guid
      const saved = await mediaService.setMediaAge(guid, age)
      if (guid !== mediaItem.value?.guid) return
      mediaItem.value.min_age = saved.min_age
      mediaItem.value.content_rating = saved.content_rating
    }
    const playButtonLabel = computed(() => {
      if (gameSession.value) return t('viewingHistory.continuePlaying')
      if (isGame.value) {
        if (availability.value?.status === 'downloadable') return t('playPage.chooseGameVersion')
        return t('common.playGame')
      }
      if (isBook.value) return t(mediaItem.value.is_audiobook ? 'common.listen' : 'common.read')
      if (isMusicType.value) {
        return remoteControlStore.hasRemoteTarget
          ? t('audioPlayer.listenOn', { device: musicDeviceName(remoteControlStore.targetDevice) })
          : t('common.listen')
      }
      const resume =
        progress.value && (isMovie.value || isEpisode.value || isShow.value || isSeason.value)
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

    const gameDownloading = computed(
      () => isGame.value && !gameSession.value && availability.value?.status === 'downloading',
    )
    const gameProgress = computed(() =>
      Math.round(readDownloadProgress(availability.value?.download_progress) ?? 0),
    )
    const hasPlayableContent = computed(() => {
      if (gameSession.value) return true
      if (gameDownloading.value) return false
      if (!isGame.value && downloadStatus.value === 'ready') return true
      if (availability.value?.status === 'request') return false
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
      return !isGame.value && (files.value.length > 0 || releases.value.length > 0)
    })

    const isUnavailable = computed(() => {
      return !gameSession.value && availability.value?.status === 'unavailable'
    })

    const isSearching = computed(() => {
      return !gameSession.value && availability.value?.status === 'searching'
    })

    // Cast members (actors and crew)
    const castMembers = computed(() => {
      if (!mediaItem.value?.cast) return []
      return mediaItem.value.cast
    })

    const { episode, seasonGuid, episodeCode, progress } = useDetailPlayback({
      mediaItem,
      isShow,
      isSeason,
      children,
      availability,
      playbackData,
      files,
      playQuery,
    })

    const {
      action: accessAction,
      busy: requesting,
      activate: activatePlay,
    } = usePlaybackAccess({
      item: mediaItem,
      availability,
      refresh: refreshAvailability,
      resumingGame: gameSession,
    })

    // Play media
    async function playMedia(newSession = false) {
      if (!mediaItem.value) return

      // Prevent double-execution
      if (playingMedia.value || savingRom.value) {
        logger.warn('playMedia already in progress, ignoring duplicate call')
        return
      }

      playingMedia.value = true

      try {
        const approved = availability.value?.access?.state === 'approved'
        if (isGame.value && !approved) {
          const target = party.selectGame(mediaItem.value)
          if (target) return await router.push(target)
          if (!newSession && (await resumeGame())) return
        }

        // For shows and seasons, use availability target
        if ((isShow.value || isSeason.value) && availability.value?.target_guid) {
          if (
            !approved &&
            (await playSelectedRemoteTarget(availability.value.target_guid, 'episode'))
          ) {
            return
          }
          router.push(`/play/${availability.value.target_guid}?type=episode`)
          return
        }

        if (isMusicType.value) {
          await playTrack(undefined, undefined, approved)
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
        if (!approved && (await playSelectedRemoteTarget(mediaItem.value.guid, getPlayType()))) {
          return
        }
        router.push({
          path: `/play/${mediaItem.value.guid}`,
          query: { type: getPlayType(), ...playQuery.value },
        })
      } catch (err) {
        logger.error('Error starting playback:', err)
      } finally {
        // Reset flag after a short delay to allow navigation
        playbackTimers.schedule(() => {
          playingMedia.value = false
        }, 1000)
      }
    }

    // Resolve only the selected entry when a collection or discography includes remote items.
    let resolvingChild = false
    async function viewChild(child) {
      if (!child || !mediaItem.value || resolvingChild) return
      if (child.guid) return router.push('/media/' + child.guid)
      const moviePart = isMovie.value && child.media_type === 'MOVIES' && child.tmdb_id
      if (!moviePart && (!authStore.isSuperuser || !child.musicbrainz_id)) return
      const parent = mediaItem.value.guid
      resolvingChild = true
      try {
        const guid = moviePart
          ? await mediaService.resolveMoviePart(parent, child.tmdb_id)
          : await mediaService.resolveMediaSelection(child)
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
      if (episode.playback_denial) return viewChild(episode)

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
      const item = mediaItem.value
      if (!item) return
      const { default: AddToListDialog } =
        await import('src/features/library/lists/AddToListDialog.vue')
      if (item.guid !== mediaGuidRef.value) return
      $q.dialog({
        component: AddToListDialog,
        componentProps: {
          mediaTitle: item.title || '',
          mediaGuid: item.guid,
          mediaType: item.media_type,
        },
      })
    }

    async function togglePlayed() {
      if (isContainerType.value) return
      try {
        await userState.togglePlayed()
      } catch (err) {
        logger.error('Error toggling played state:', err)
        $q.notify({ type: 'negative', message: t('common.actionFailed') })
      }
    }

    return {
      loading,
      preview,
      error,
      mediaItem,
      files,
      episode,
      seasonGuid,
      progress,
      adminOpen,
      historyOpen,
      selectEdition,
      canRateAge,
      showAdminTools,
      saveMediaAge,
      fileDuration,
      playbackData,
      playQuery,
      returnToLibrary,
      children,
      releases,
      externalLinks,
      feedbackSupported,
      lastPlayed,
      gameSession,
      gamePreview,
      playingMedia,
      savingRom,
      isPlayed,
      togglingPlayed,
      loadingInstantMix,
      isFavorited,
      favoriteMonitored,
      togglingFavorite,
      refreshingMetadata,
      reloadMetadata,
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
      playButtonLabel,
      accessAction,
      requesting,
      activatePlay,
      gameDownloading,
      gameProgress,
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
      loadMediaItem,
      reprobeFile,
      reprobeAllFiles,
      deleteFile,
      refreshMetadata,
      addToList,
      toggleFavorite,
      togglePlayed,
      playInstantMix,
      openMusicMix,
      formatTrackDuration,
      groupedTracks,
      offlineAlbum,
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
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  column-gap: 10px;
  margin-bottom: 8px;
  color: #e4e9f4;
  font-weight: 550;
  span {
    text-transform: uppercase;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.12em;
    color: #bcd2ef;
  }
  a {
    text-decoration: none;
    color: inherit;
    overflow-wrap: anywhere;
    &:hover,
    &:focus-visible {
      text-decoration: underline;
    }
    + a::before {
      content: '·';
      margin-right: 10px;
    }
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
  background: $dark;
}

.admin-sheet {
  width: 1400px;
  max-width: 95vw;
}
.admin-sheet .q-bar {
  position: sticky;
  top: 0;
  z-index: 3;
  min-height: 48px;
}
.resume-line {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  margin: 0 0 14px;
  color: #d5dce7;
  font-size: 14px;
  strong {
    font-size: 16px;
    color: white;
  }
  .q-linear-progress {
    width: clamp(90px, 12vw, 180px);
  }
}
.detail-main {
  min-width: 0;
}
@media (min-width: 1100px) {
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
