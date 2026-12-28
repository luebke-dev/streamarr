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
      :data-tv-play="!playDisabled && !playLoading && playIcon === 'mdi-play' ? '' : undefined"
      @tv-play="!playDisabled && !playLoading && playIcon === 'mdi-play' && $emit('play')"
      :outline="playOutline"
      size="md"
      @click="$emit('play')"
      :loading="playLoading"
      :disable="playDisabled"
    />

    <!-- Add to List Button -->
    <q-btn
      v-if="showAddToList"
      color="grey-7"
      icon="mdi-playlist-plus"
      :aria-label="addToListLabel"
      outline
      size="md"
      @click="$emit('addToList')"
    >
      <q-tooltip>{{ addToListLabel }}</q-tooltip>
    </q-btn>

    <!-- Favorite Button -->
    <q-btn
      v-if="showFavorite"
      :aria-label="isFavorited ? removeFromFavoritesLabel : addToFavoritesLabel"
      :color="isFavorited ? 'red' : 'grey-7'"
      :icon="isFavorited ? 'mdi-heart' : 'mdi-heart-outline'"
      :outline="!isFavorited"
      size="md"
      @click="$emit('toggleFavorite')"
      :loading="favoriteLoading"
    >
      <q-badge v-if="isFavorited && monitored" floating color="primary" rounded>
        <q-icon name="mdi-download-circle" size="14px" />
        <q-tooltip>{{ $t('favorites.monitoredTooltip') }}</q-tooltip>
      </q-badge>
      <q-tooltip>{{ isFavorited ? removeFromFavoritesLabel : addToFavoritesLabel }}</q-tooltip>
    </q-btn>

    <slot name="feedback" />

    <!-- Played Button -->
    <q-btn
      v-if="showPlayed"
      :color="isPlayed ? 'positive' : 'grey-7'"
      :icon="isPlayed ? 'mdi-check-circle' : 'mdi-check-circle-outline'"
      :aria-label="isPlayed ? markUnplayedLabel : markPlayedLabel"
      :outline="!isPlayed"
      size="md"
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
      outline
      size="md"
      @click="$emit('searchReleases')"
      :loading="searchReleasesLoading"
    >
      <q-tooltip>{{ searchReleasesLabel }}</q-tooltip>
    </q-btn>

    <slot name="custom-actions" />

    <q-btn
      v-if="showInstantMix || showRefreshMetadata || showAdmin || showHistory"
      outline
      color="grey-7"
      icon="mdi-dots-horizontal"
      :aria-label="t('playPage.gameMore')"
      :loading="refreshMetadataLoading || instantMixLoading"
    >
      <q-menu auto-close
        ><q-list>
          <q-item v-if="showInstantMix" clickable @click="$emit('instantMix')"
            ><q-item-section>{{ instantMixLabel }}</q-item-section></q-item
          >
          <q-item v-if="showAdmin" clickable @click="$emit('admin')">
            <q-item-section>{{ t('mediaDetail.manageMedia') }}</q-item-section>
          </q-item>
          <q-item v-if="showHistory" clickable @click="$emit('history')">
            <q-item-section>{{ t('acquisition.files.title') }}</q-item-section>
          </q-item>
          <q-item v-if="showRefreshMetadata" clickable @click="$emit('refreshMetadata')"
            ><q-item-section>{{ refreshMetadataLabel }}</q-item-section></q-item
          >
        </q-list></q-menu
      >
    </q-btn>
    <!-- Back Button -->
    <q-btn
      v-if="showBack"
      color="grey-7"
      icon="mdi-arrow-left"
      :aria-label="backLabel"
      outline
      size="md"
      @click="$emit('back')"
    >
      <q-tooltip>{{ backLabel }}</q-tooltip>
    </q-btn>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const { t } = useI18n()

const props = defineProps({
  // Visibility props
  showPlay: { type: Boolean, default: true },
  showAddToList: { type: Boolean, default: true },
  showFavorite: { type: Boolean, default: true },
  showPlayed: { type: Boolean, default: false },
  showSearchReleases: { type: Boolean, default: false },
  showInstantMix: { type: Boolean, default: false },
  showAdmin: Boolean,
  showHistory: Boolean,
  showRefreshMetadata: { type: Boolean, default: false },
  showBack: { type: Boolean, default: false },

  // State props
  isFavorited: { type: Boolean, default: false },
  monitored: { type: Boolean, default: false },
  isPlayed: { type: Boolean, default: false },

  // Play button customization
  playIcon: { type: String, default: 'mdi-play' },
  playColor: { type: String, default: 'primary' },
  playOutline: { type: Boolean, default: false },

  // Loading props
  playDisabled: Boolean,
  playLoading: { type: Boolean, default: false },
  favoriteLoading: { type: Boolean, default: false },
  playedLoading: { type: Boolean, default: false },
  searchReleasesLoading: { type: Boolean, default: false },
  instantMixLoading: { type: Boolean, default: false },
  refreshMetadataLoading: { type: Boolean, default: false },

  // Label props (with defaults from i18n)
  playLabel: { type: String, default: null },
  addToListLabel: { type: String, default: null },
  addToFavoritesLabel: { type: String, default: null },
  removeFromFavoritesLabel: { type: String, default: null },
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
  'togglePlayed',
  'searchReleases',
  'instantMix',
  'admin',
  'history',
  'refreshMetadata',
  'back',
])
</script>

<style scoped lang="scss">
.detail-actions {
  gap: 8px;
  align-items: center;
  // Custom actions in the slot share the same size, focus ring and shape.
  :deep(.q-btn) {
    min-height: 44px;
    border-radius: 12px;
  }
  .q-btn[data-tv-default] {
    padding-inline: 24px;
    min-height: 48px;
    font-size: 16px !important;
  }
  :deep(.q-btn[aria-label]:not([data-tv-default])) {
    width: 44px;
    padding: 0;
    border-radius: 50%;
    &.q-btn--outline {
      background: #ffffff14 !important;
      color: #f0f3fb !important;
      &::before {
        border: 1px solid #ffffff20;
      }
    }
  }
  :deep(.q-btn:focus-visible) {
    outline: 3px solid white;
    outline-offset: 3px;
  }
}
@media (max-width: 640px) {
  .detail-actions {
    justify-content: center;
    .q-btn[data-tv-default] {
      flex: 1 1 100%;
    }
    .q-btn[data-tv-default]:nth-last-child(-n + 2) {
      flex: 1 1 60%;
    }
  }
}
</style>
