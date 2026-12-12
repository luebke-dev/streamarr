<template>
  <div class="row detail-actions">
    <!-- Play Button -->
    <q-btn
      v-if="showPlay"
      :color="playColor"
      :icon="playIcon"
      :label="playLabel"
      :aria-label="playLabel"
      data-tv-default
      @tv-play="!playLoading && playIcon === 'mdi-play' && $emit('play')"
      :outline="playOutline"
      :size="$q.screen.gt.lg ? 'lg' : 'md'"
      @click="$emit('play')"
      :loading="playLoading"
    />

    <!-- Add to List Button -->
    <q-btn
      v-if="showAddToList && !demo"
      color="grey-7"
      icon="mdi-playlist-plus"
      :aria-label="addToListLabel"
      :label="$q.screen.gt.lg ? addToListLabel : ''"
      outline
      :size="$q.screen.gt.lg ? 'lg' : 'md'"
      @click="$emit('addToList')"
    >
      <q-tooltip v-if="!$q.screen.gt.lg">{{ addToListLabel }}</q-tooltip>
    </q-btn>

    <!-- Favorite Button -->
    <q-btn
      v-if="showFavorite"
      :aria-label="isFavorited ? removeFromFavoritesLabel : addToFavoritesLabel"
      :color="isFavorited ? 'red' : 'grey-7'"
      :icon="isFavorited ? 'mdi-heart' : 'mdi-heart-outline'"
      :label="$q.screen.gt.lg ? (isFavorited ? removeFromFavoritesLabel : addToFavoritesLabel) : ''"
      :outline="!isFavorited"
      :size="$q.screen.gt.lg ? 'lg' : 'md'"
      @click="$emit('toggleFavorite')"
      :loading="favoriteLoading"
    >
      <q-badge v-if="isFavorited && monitored" floating color="primary" rounded>
        <q-icon name="mdi-download-circle" size="14px" />
        <q-tooltip>{{ $t('favorites.monitoredTooltip') }}</q-tooltip>
      </q-badge>
      <q-tooltip>{{ isFavorited ? removeFromFavoritesLabel : addToFavoritesLabel }}</q-tooltip>
    </q-btn>

    <!-- Like Button -->
    <q-btn
      v-if="showLike && !demo"
      :color="isLiked ? 'primary' : 'grey-7'"
      :icon="isLiked ? 'mdi-thumb-up' : 'mdi-thumb-up-outline'"
      :aria-label="isLiked ? unlikeLabel : likeLabel"
      :label="$q.screen.gt.lg ? (isLiked ? unlikeLabel : likeLabel) : ''"
      :outline="!isLiked"
      :size="$q.screen.gt.lg ? 'lg' : 'md'"
      @click="$emit('toggleLike')"
      :loading="likeLoading"
    >
      <q-tooltip>{{ isLiked ? unlikeLabel : likeLabel }}</q-tooltip>
    </q-btn>

    <!-- Played Button -->
    <q-btn
      v-if="showPlayed && !demo"
      :color="isPlayed ? 'positive' : 'grey-7'"
      :icon="isPlayed ? 'mdi-check-circle' : 'mdi-check-circle-outline'"
      :aria-label="isPlayed ? markUnplayedLabel : markPlayedLabel"
      :label="$q.screen.gt.lg ? (isPlayed ? markUnplayedLabel : markPlayedLabel) : ''"
      :outline="!isPlayed"
      :size="$q.screen.gt.lg ? 'lg' : 'md'"
      @click="$emit('togglePlayed')"
      :loading="playedLoading"
    >
      <q-tooltip>{{ isPlayed ? markUnplayedLabel : markPlayedLabel }}</q-tooltip>
    </q-btn>

    <!-- Search Releases Button -->
    <q-btn
      v-if="showSearchReleases"
      color="grey-7"
      icon="mdi-magnify"
      :aria-label="searchReleasesLabel"
      :label="$q.screen.gt.lg ? searchReleasesLabel : ''"
      outline
      :size="$q.screen.gt.lg ? 'lg' : 'md'"
      @click="$emit('searchReleases')"
      :loading="searchReleasesLoading"
    >
      <q-tooltip v-if="!$q.screen.gt.lg">{{ searchReleasesLabel }}</q-tooltip>
    </q-btn>

    <q-btn
      v-if="$q.screen.lt.md && ((showInstantMix && !demo) || showRefreshMetadata)"
      outline
      color="grey-7"
      icon="mdi-dots-horizontal"
      :aria-label="t('playPage.gameMore')"
      :loading="refreshMetadataLoading || instantMixLoading"
    >
      <q-menu auto-close
        ><q-list>
          <q-item v-if="showInstantMix && !demo" clickable @click="$emit('instantMix')"
            ><q-item-section>{{ instantMixLabel }}</q-item-section></q-item
          >
          <q-item v-if="showRefreshMetadata" clickable @click="$emit('refreshMetadata')"
            ><q-item-section>{{ refreshMetadataLabel }}</q-item-section></q-item
          >
        </q-list></q-menu
      >
    </q-btn>
    <template v-else>
      <!-- Instant Mix Button -->
      <q-btn
        v-if="showInstantMix && !demo"
        color="grey-7"
        icon="mdi-shuffle-variant"
        :aria-label="instantMixLabel"
        :label="$q.screen.gt.lg ? instantMixLabel : ''"
        outline
        :size="$q.screen.gt.lg ? 'lg' : 'md'"
        @click="$emit('instantMix')"
        :loading="instantMixLoading"
      >
        <q-tooltip v-if="!$q.screen.gt.lg">{{ instantMixLabel }}</q-tooltip>
      </q-btn>

      <!-- Refresh Metadata Button -->
      <q-btn
        v-if="showRefreshMetadata"
        color="grey-7"
        icon="mdi-refresh"
        :aria-label="refreshMetadataLabel"
        :label="$q.screen.gt.lg ? refreshMetadataLabel : ''"
        outline
        :size="$q.screen.gt.lg ? 'lg' : 'md'"
        @click="$emit('refreshMetadata')"
        :loading="refreshMetadataLoading"
      >
        <q-tooltip v-if="!$q.screen.gt.lg">{{ refreshMetadataLabel }}</q-tooltip>
      </q-btn>
    </template>
    <!-- Back Button -->
    <q-btn
      v-if="showBack"
      color="grey-7"
      icon="mdi-arrow-left"
      :aria-label="backLabel"
      :label="$q.screen.gt.lg ? backLabel : ''"
      outline
      :size="$q.screen.gt.lg ? 'lg' : 'md'"
      @click="$emit('back')"
    >
      <q-tooltip v-if="!$q.screen.gt.lg">{{ backLabel }}</q-tooltip>
    </q-btn>

    <!-- Custom Actions Slot -->
    <slot name="custom-actions"></slot>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'

const demo = process.env.STREAMARR_DEMO
const $q = useQuasar()
const { t } = useI18n()

const props = defineProps({
  // Visibility props
  showPlay: { type: Boolean, default: true },
  showAddToList: { type: Boolean, default: true },
  showFavorite: { type: Boolean, default: true },
  showLike: { type: Boolean, default: false },
  showPlayed: { type: Boolean, default: false },
  showSearchReleases: { type: Boolean, default: false },
  showInstantMix: { type: Boolean, default: false },
  showRefreshMetadata: { type: Boolean, default: false },
  showBack: { type: Boolean, default: false },

  // State props
  isFavorited: { type: Boolean, default: false },
  monitored: { type: Boolean, default: false },
  isLiked: { type: Boolean, default: false },
  isPlayed: { type: Boolean, default: false },

  // Play button customization
  playIcon: { type: String, default: 'mdi-play' },
  playColor: { type: String, default: 'primary' },
  playOutline: { type: Boolean, default: false },

  // Loading props
  playLoading: { type: Boolean, default: false },
  favoriteLoading: { type: Boolean, default: false },
  likeLoading: { type: Boolean, default: false },
  playedLoading: { type: Boolean, default: false },
  searchReleasesLoading: { type: Boolean, default: false },
  instantMixLoading: { type: Boolean, default: false },
  refreshMetadataLoading: { type: Boolean, default: false },

  // Label props (with defaults from i18n)
  playLabel: { type: String, default: null },
  addToListLabel: { type: String, default: null },
  addToFavoritesLabel: { type: String, default: null },
  removeFromFavoritesLabel: { type: String, default: null },
  likeLabel: { type: String, default: null },
  unlikeLabel: { type: String, default: null },
  markPlayedLabel: { type: String, default: null },
  markUnplayedLabel: { type: String, default: null },
  searchReleasesLabel: { type: String, default: null },
  instantMixLabel: { type: String, default: null },
  refreshMetadataLabel: { type: String, default: null },
  backLabel: { type: String, default: null },
})

// Computed labels with defaults
const playLabel = computed(() => props.playLabel || t('common.play'))
const addToListLabel = props.addToListLabel || t('common.addToList')
const addToFavoritesLabel = props.addToFavoritesLabel || t('common.addToFavorites')
const removeFromFavoritesLabel = props.removeFromFavoritesLabel || t('common.removeFromFavorites')
const likeLabel = props.likeLabel || t('common.like')
const unlikeLabel = props.unlikeLabel || t('common.unlike')
const markPlayedLabel = props.markPlayedLabel || t('common.markPlayed')
const markUnplayedLabel = props.markUnplayedLabel || t('common.markUnplayed')
const searchReleasesLabel = props.searchReleasesLabel || t('common.searchReleases')
const instantMixLabel = props.instantMixLabel || t('common.instantMix')
const refreshMetadataLabel = props.refreshMetadataLabel || t('common.refreshMetadata')
const backLabel = props.backLabel || t('common.back')

defineEmits([
  'play',
  'addToList',
  'toggleFavorite',
  'toggleLike',
  'togglePlayed',
  'searchReleases',
  'instantMix',
  'refreshMetadata',
  'back',
])
</script>

<style scoped lang="scss">
.detail-actions {
  gap: 8px;
}

@media (max-width: 768px) {
  .detail-actions {
    justify-content: space-evenly;
    row-gap: 12px;
    column-gap: 2px;

    .q-btn {
      min-height: 44px;
      min-width: 44px;
      padding: 0;
      border-radius: 50%;
    }
    .q-btn[data-tv-default] {
      flex: 0 0 100%;
      min-height: 48px;
      border-radius: 12px;
      font-size: 16px !important;
    }
    .q-btn--outline:not([data-tv-default]) {
      background: #ffffff12 !important;
      color: #e4e9f2 !important;
      &::before {
        border: 0;
      }
    }
  }
}
</style>
