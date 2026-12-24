<template>
  <MediaRowSection
    class="similar-media-row"
    :title="$t('recs.similar_to', { title: itemTitle })"
    :items="items"
    :loading="loading"
    @item-click="navigateToItem"
    @play-item="playItem"
  />
</template>

<script setup>
import { ref, watch } from 'vue'
import { logger } from 'src/shared/utils/logger'
import { getSimilarMedia } from 'src/features/library/recommendations'
import { useMediaRowActions } from 'src/features/library/home/useMediaSection'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const props = defineProps({
  itemGuid: { type: String, required: true },
  itemTitle: { type: String, default: '' },
  limit: { type: Number, default: 20 },
})

const { navigateToItem, playItem } = useMediaRowActions()
const items = ref([])
const loading = ref(false)

watch(
  () => [props.itemGuid, props.limit],
  async ([guid, limit], _, onCleanup) => {
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    items.value = []
    loading.value = !!guid
    if (!guid) return
    try {
      const data = await getSimilarMedia(guid, limit, controller.signal)
      if (!controller.signal.aborted)
        items.value = (data || []).filter((item) => item?.guid && item.title)
    } catch (error) {
      if (!controller.signal.aborted) logger.error('Error loading similar items:', error)
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  },
  { immediate: true },
)
</script>

<style scoped>
.similar-media-row {
  margin-top: 2rem;
  padding-inline: 0;
}
</style>
