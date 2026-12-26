<template>
  <nav class="music-links" :aria-label="t('audioPlayer.browse')">
    <q-btn
      v-for="group in groups"
      :key="group.label"
      flat
      no-caps
      :to="{ path: '/search', query: group.query }"
      :aria-label="t('audioPlayer.' + group.label)"
    >
      <q-icon v-if="group.icon" :name="group.icon" size="19px" />
      <span>{{ t('audioPlayer.' + group.label) }}</span>
    </q-btn>
  </nav>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import { buildSearchQueryParams } from 'src/features/library/home/useSectionData'

const { t } = useI18n()
const groups = [
  { label: 'albums', params: { media_type: 'ALBUMS' } },
  { label: 'artists', params: { media_type: 'ARTISTS' } },
  { label: 'songs', params: { media_type: 'SONGS' } },
  {
    label: 'favorites',
    icon: 'mdi-heart-outline',
    params: { media_type: 'MUSIC', is_favorite: 'true' },
  },
].map(({ params, ...group }) => ({
  ...group,
  query: Object.fromEntries(buildSearchQueryParams(params)),
}))
</script>

<style lang="scss" scoped>
.music-links {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-inline: -10px;
  color: #ddd;
  .q-btn {
    min-height: 40px;
    padding: 4px 10px;
    border-radius: 8px;
  }
  .q-icon {
    margin-right: 6px;
  }
  @media (max-width: 599px) {
    margin-inline: -6px;
    flex: 1 1 100%;
    justify-content: space-between;
    .q-btn {
      padding-inline: 6px;
      min-height: 44px;
      min-width: 44px;
    }
  }
  @media (max-width: 374px) {
    .q-icon {
      margin: 0;
      + span {
        display: none;
      }
    }
  }
}
</style>
