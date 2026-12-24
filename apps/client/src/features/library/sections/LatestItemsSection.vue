<template>
  <MediaRowSection
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
    :title="sectionTitle"
    :items="items"
    :loading="loading"
    :show-see-all="true"
    :empty-text="t('pageLayouts.noLatestItems')"
    empty-icon="mdi-clock-outline"
    @see-all="viewAll"
  >
    <template #caption="{ item }">
      <div
        v-if="getItemType(item) === 'game' && item.availability_status !== 'available'"
        class="text-grey-5 text-center"
      >
        {{
          $t(
            'viewingHistory.' +
              (item.availability_status === 'downloadable' ? 'gameDownload' : 'gameUnknown'),
          )
        }}
      </div>
    </template>
  </MediaRowSection>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { cachedApiGet } from 'src/shared/api/cachedRequests'
import { useSectionData } from 'src/features/library/home/useSectionData'
import { useMediaSection } from 'src/features/library/home/useMediaSection'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const { t } = useI18n()
const router = useRouter()
const { getItemType } = useMediaSection()

const sectionTitle = computed(() => props.section.title || t('pageLayouts.latestItems'))
const effectiveMediaType = computed(
  () => props.section.config?.media_type || props.mediaType || null,
)
const maxItems = computed(() => props.section.config?.max_items || 20)

function viewAll() {
  const params = new URLSearchParams()
  const mediaType = effectiveMediaType.value
  if (mediaType) params.set('media_type', mediaType)
  params.set('sort_by', 'created_at')
  params.set('sort_order', 'desc')
  router.push(`/search?${params.toString()}`)
}

const { items, loading } = useSectionData({
  section: () => props.section,
  mediaType: () => props.mediaType,
  loader: async () => {
    const params = { limit: maxItems.value }
    if (effectiveMediaType.value) params.media_type = effectiveMediaType.value
    const response = await cachedApiGet(
      '/api/suggestions/latest',
      { params },
      { ttlMs: 2 * 60_000, staleTtlMs: 20 * 60_000 },
    )
    return response.data.items || []
  },
})
</script>
