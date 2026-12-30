<template>
  <MediaRowSection
    v-if="collection?.parts?.length"
    class="related-media-row"
    :title="collection.name || $t('recs.movie_collection')"
    :items="collection.parts"
    :current-guid="itemGuid"
    @item-click="openPart"
    @play-item="openPart"
  />
  <MediaRowSection
    class="related-media-row"
    :title="$t('recs.similar_to', { title: itemTitle })"
    :items="similar"
    :loading="loading"
    @item-click="navigateToItem"
    @play-item="playItem"
  />
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { logger } from 'src/shared/utils/logger'
import { getMovieCollection, getSimilarMedia } from 'src/features/library/recommendations'
import { useMediaRowActions } from 'src/features/library/home/useMediaSection'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'

const props = defineProps({
  itemGuid: { type: String, required: true },
  itemTitle: { type: String, default: '' },
  loadCollection: Boolean,
  limit: { type: Number, default: 20 },
})

const emit = defineEmits(['open-part'])
const { navigateToItem, playItem } = useMediaRowActions()
const items = ref([])
const collection = ref(null)
const similar = computed(() => {
  if (!collection.value?.parts?.length) return items.value
  const shown = new Set(collection.value.parts.map((part) => part.guid))
  return items.value.filter((item) => !shown.has(item.guid))
})
const loading = ref(false)

function openPart(part) {
  if (part.guid !== props.itemGuid) emit('open-part', part)
}

// A slow or unreachable recommendations service must not hide the film series.
watch(
  () => props.loadCollection && props.itemGuid,
  async (guid, _, onCleanup) => {
    collection.value = null
    if (!guid) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    try {
      const data = await getMovieCollection(guid, controller.signal)
      if (!controller.signal.aborted) collection.value = data
    } catch (error) {
      if (!controller.signal.aborted) logger.error('Error loading movie collection:', error)
    }
  },
  { immediate: true },
)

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
.related-media-row {
  margin-top: 2rem;
  padding-inline: 0;
}
</style>
