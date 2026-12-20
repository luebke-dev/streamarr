<template>
  <MediaRowSection
    v-if="mixForYou"
    :title="$t('recs.for_you')"
    :items="mixedItems"
    :loading="loading"
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
  />
  <div v-else-if="prefixMode">
    <MediaRowSection
      @play-item="$emit('play-item', $event)"
      @item-click="$emit('navigate-to-item', $event)"
      v-for="sub in prefixLists"
      :key="sub.guid"
      :title="getListName(sub)"
      :items="sub.items"
    />
  </div>

  <!-- Normal single-list mode -->
  <MediaRowSection
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
    v-else
    :title="sectionTitle"
    :items="items"
    :loading="loading"
    :show-see-all="!!listGuid"
    @see-all="viewAll"
  />
</template>

<script setup>
import { ref, onMounted, computed, watch } from 'vue'
import { useRouter } from 'vue-router'
import { cachedApiGet } from 'src/composables/useApiResponseCache'
import { logger } from 'src/utils/logger'
import { useMediaSection } from 'src/composables/useMediaSection'
import { useListTranslation } from 'src/composables/useListTranslation'
import MediaRowSection from 'src/components/sections/MediaRowSection.vue'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const router = useRouter()
const { getPosterUrl } = useMediaSection()
const { getListName } = useListTranslation()

const items = ref([])
const loading = ref(false)
const listData = ref(null)
const resolvedListGuid = ref(null)
const prefixLists = ref([])
const hasRenderedItems = computed(() =>
  Object.prototype.hasOwnProperty.call(props.section, 'rendered_items'),
)
const hasRenderedPrefixLists = computed(() =>
  Object.prototype.hasOwnProperty.call(props.section, 'rendered_prefix_lists'),
)
const prefixMode = computed(() => !!props.section.config?.list_update_source_prefix)

const mixForYou = computed(
  () => !props.mediaType && props.section.config?.list_update_source_prefix === 'rec:for_you:',
)

// Preserve the recommendation ranking within each source, including cached home layouts.
const mixedItems = computed(() => {
  const sources = prefixLists.value.map((list) => list.items || [])
  const limit = Math.max(1, Number(props.section.config?.max_items) || 20)
  const seen = new Set()
  const result = []
  const longest = Math.max(0, ...sources.map((source) => source.length))
  for (let rank = 0; rank < longest; rank++) {
    for (const source of sources) {
      const item = source[rank]
      if (!item) continue
      const key = item.guid || item.id
      if (key == null || seen.has(key)) continue
      seen.add(key)
      result.push(item)
      if (result.length >= limit) return result
    }
  }
  return result
})

const listGuid = computed(
  () =>
    resolvedListGuid.value || props.section.rendered_list_guid || props.section.config?.list_guid,
)
const sectionTitle = computed(() => {
  if (listData.value) return getListName(listData.value)
  return props.section.title || 'List'
})

function viewAll() {
  if (listGuid.value) {
    router.push(`/lists/${listGuid.value}`)
  }
}

async function resolveListBySource() {
  const updateSource = props.section.config?.list_update_source
  if (!updateSource) return null
  try {
    const resp = await cachedApiGet(
      '/api/lists',
      {
        params: { owner: 'me', update_source: updateSource, per_page: 1 },
      },
      { ttlMs: 5 * 60_000, staleTtlMs: 30 * 60_000 },
    )
    const list = (resp.data.items || [])[0]
    return list ? list.guid : null
  } catch (error) {
    logger.error('Error resolving list by update_source:', error)
    return null
  }
}

async function loadFromGuid(guid) {
  // Load list metadata for name
  try {
    const listResp = await cachedApiGet(
      `/api/lists/${guid}`,
      {},
      { ttlMs: 5 * 60_000, staleTtlMs: 30 * 60_000 },
    )
    listData.value = listResp.data
  } catch (e) {
    // List metadata is cosmetic for the section header; tolerate fetch failures
    logger.warn('Failed to load list metadata', e)
  }

  const response = await cachedApiGet(
    `/api/lists/${guid}/items`,
    {
      params: { per_page: props.section.config?.max_items || 20 },
    },
    { ttlMs: 2 * 60_000, staleTtlMs: 30 * 60_000 },
  )
  const f = props.section.config?.filters || {}
  return (response.data.items || [])
    .filter((item) => item.item_data)
    .map((item) => ({
      ...item.item_data,
      guid: item.item_data.guid || item.item_guid,
      type: item.item_data.type || item.item_type,
    }))
    .filter((item) => {
      if (f.has_poster === true && !item.poster_path) return false
      if (f.has_poster === false && item.poster_path) return false
      if (f.has_description === true && !item.description) return false
      if (f.has_description === false && item.description) return false
      return getPosterUrl(item)
    })
}

async function loadPrefixLists() {
  const prefix = props.section.config?.list_update_source_prefix
  if (!prefix) return
  loading.value = true
  try {
    const resp = await cachedApiGet(
      '/api/lists',
      {
        params: { owner: 'me', update_source_prefix: prefix, per_page: 20 },
      },
      { ttlMs: 5 * 60_000, staleTtlMs: 30 * 60_000 },
    )
    const lists = resp.data.items || []
    const out = []
    const max = props.section.config?.max_rows || 3
    for (const l of lists.slice(0, max)) {
      try {
        const items = await loadFromGuid(l.guid)
        if (items.length) {
          out.push({ ...l, items })
        }
      } catch (error) {
        logger.error('Error loading prefix list items:', error)
      }
    }
    prefixLists.value = out
  } catch (error) {
    logger.error('Error loading prefix lists:', error)
    prefixLists.value = []
  } finally {
    loading.value = false
  }
}

async function loadListItems() {
  if (prefixMode.value && hasRenderedPrefixLists.value) {
    prefixLists.value = props.section.rendered_prefix_lists || []
    loading.value = false
    return
  }

  if (hasRenderedItems.value) {
    items.value = props.section.rendered_items || []
    resolvedListGuid.value = props.section.rendered_list_guid || null
    loading.value = false
    return
  }

  if (prefixMode.value) {
    await loadPrefixLists()
    return
  }

  let guid = props.section.config?.list_guid
  if (!guid && props.section.config?.list_update_source) {
    guid = await resolveListBySource()
    resolvedListGuid.value = guid
  }
  if (!guid) return

  loading.value = true
  try {
    items.value = await loadFromGuid(guid)
  } catch (error) {
    logger.error('Error loading list items:', error)
    items.value = []
  } finally {
    loading.value = false
  }
}

onMounted(loadListItems)
watch(
  () => [
    props.section.config,
    props.section.rendered_items,
    props.section.rendered_prefix_lists,
    props.section.rendered_list_guid,
  ],
  loadListItems,
  { deep: true },
)
</script>
