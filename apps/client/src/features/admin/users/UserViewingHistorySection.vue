<template>
  <UserRecordPanel
    :title="t('adminUserPage.viewingHistory')"
    :empty="t('adminUserPage.noViewingHistory')"
    icon="mdi-history"
    :user-guid="userGuid"
    :read="getUserViewingHistory"
    :columns="columns"
    paged
  >
    <template #media="props">
      <div class="row items-center no-wrap q-gutter-sm">
        <ArtworkImage
          v-if="props.row.media_item?.poster_path || props.row.show_guid"
          :src="getPosterUrl(props.row, { size: 'w92' })"
          width="40px"
          :ratio="2 / 3"
          class="rounded-borders"
        />
        <div>
          <div class="text-weight-medium">
            {{ getTitle(props.row, t('adminUserPage.unknown')) }}
          </div>
        </div>
      </div>
    </template>

    <template #type="{ value }">
      <span class="record-tag">{{ getContentTypeLabel(value) }}</span>
    </template>
    <template #progress="props">
      <span v-if="props.row.content_type === 'game'">—</span>
      <div v-else class="row items-center q-gutter-sm" style="min-width: min(100%, 96px)">
        <q-linear-progress
          :value="(props.row.progress_percentage || 0) / 100"
          :color="props.row.is_completed ? 'positive' : 'primary'"
          track-color="grey-3"
          rounded
          size="8px"
          class="col"
        />
        <span class="text-caption" style="min-width: 35px">
          {{ Math.round(props.row.progress_percentage || 0) }}%
        </span>
      </div>
    </template>

    <template #duration="props">
      <template v-if="props.row.content_type === 'game'">{{
        formatTime(props.row.progress_seconds)
      }}</template>
      <template v-else-if="props.row.duration_seconds"
        >{{ formatTime(props.row.progress_seconds) }} /
        {{ formatTime(props.row.duration_seconds) }}</template
      >
      <span v-else>—</span>
    </template>

    <template #completed="props">
      <q-icon
        :name="props.row.is_completed ? 'mdi-check-circle' : 'mdi-clock-outline'"
        :color="props.row.is_completed ? 'positive' : 'grey'"
        size="sm"
      />
    </template>

    <template #lastWatched="props">
      {{ formatLocaleDate(props.row.last_watched_at) }}
    </template>
  </UserRecordPanel>
</template>
<script setup>
import UserRecordPanel from './UserRecordPanel.vue'
import { getUserViewingHistory } from 'src/features/admin/access/accessAdminService'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatTime, formatDate } from 'src/shared/composables/useMediaFormatters'
import { useViewingHistory } from 'src/features/playback/progress/useViewingHistory'

defineProps({ userGuid: { type: String, required: true } })

const { t, locale } = useI18n()
const { getTitle, getPosterUrl } = useViewingHistory()

const columns = computed(() => [
  {
    name: 'media',
    label: t('adminUserPage.historyTitle'),
    field: 'media_item',
    align: 'left',
  },
  { name: 'type', label: t('adminUserPage.historyType'), field: 'content_type', align: 'center' },
  {
    name: 'progress',
    label: t('adminUserPage.historyProgress'),
    field: 'progress_percentage',
    align: 'left',
  },
  {
    name: 'duration',
    label: t('adminUserPage.historyDuration'),
    field: 'duration_seconds',
    align: 'left',
  },
  {
    name: 'completed',
    label: t('adminUserPage.historyCompleted'),
    field: 'is_completed',
    align: 'center',
  },
  {
    name: 'lastWatched',
    label: t('adminUserPage.historyLastWatched'),
    field: 'last_watched_at',
    align: 'left',
  },
])

const getContentTypeLabel = (type) => {
  const labels = {
    movie: t('adminUserPage.typeMovie'),
    episode: t('adminUserPage.typeEpisode'),
    show: t('adminUserPage.typeShow'),
    game: t('adminUserPage.typeGame'),
  }
  return labels[type] || type
}

const formatLocaleDate = (date) =>
  formatDate(date, { locale: locale.value, fallback: t('adminUserPage.unknown') })
</script>
