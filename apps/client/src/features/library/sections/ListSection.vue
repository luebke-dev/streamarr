<template>
  <MediaRowSection
    v-if="forYou"
    :title="section.title || $t('recs.for_you')"
    :items="recommendations"
    :see-all-filters="rowFilters({ for_you: true })"
    :loading="loading"
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
  />
  <div v-else-if="prefix">
    <DeferredSection
      v-for="(sub, i) in prefixLists"
      :key="sub.guid"
      :row-key="`${section.guid}/${sub.guid}`"
      :eager="i === 0"
    >
      <MediaRowSection
        :title="getListName(sub)"
        :items="sub.items"
        :see-all-filters="sub.guid ? rowFilters({ list_guid: sub.guid }) : null"
        @play-item="$emit('play-item', $event)"
        @item-click="$emit('navigate-to-item', $event)"
      />
    </DeferredSection>
  </div>

  <!-- Normal single-list mode -->
  <MediaRowSection
    v-else
    :title="sectionTitle || $t('listPage.list')"
    :items="items"
    :loading="loading"
    :see-all-filters="listGuid ? rowFilters({ list_guid: listGuid }) : null"
    @play-item="$emit('play-item', $event)"
    @item-click="$emit('navigate-to-item', $event)"
  />
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import {
  findSectionLists,
  sectionListByGuid,
  sectionListBySource,
  sectionListItems,
} from 'src/features/library/lists/sectionLists'
import { logger } from 'src/shared/utils/logger'
import { itemsForLibrary } from 'src/shared/composables/useMediaFormatters'
import { useMediaSection } from 'src/features/library/home/useMediaSection'
import { useListTranslation } from 'src/features/library/lists/useListTranslation'
import MediaRowSection from 'src/features/library/sections/MediaRowSection.vue'
import DeferredSection from './DeferredSection.vue'
import { SECTION_LIMITS } from './sectionRegistry'

const props = defineProps({
  section: { type: Object, required: true },
  mediaType: { type: String, default: null },
})

defineEmits(['navigate-to-item', 'play-item'])

const { getPosterUrl } = useMediaSection()
const { getListName } = useListTranslation()

const loading = ref(false)
const loaded = ref({})
const prefix = computed(() => props.section.config?.list_update_source_prefix)
const forYou = computed(() => prefix.value === 'rec:for_you:')
const items = computed(() =>
  itemsForLibrary(props.section.rendered_items ?? loaded.value.items ?? [], props.mediaType),
)
const prefixLists = computed(() => {
  const lists = props.section.rendered_prefix_lists ?? loaded.value.lists ?? []
  // Also scope cached layouts from servers that returned every recommendation list.
  if (!props.mediaType) return lists
  return lists
    .map((list) => ({ ...list, items: itemsForLibrary(list.items || [], props.mediaType) }))
    .filter((list) => list.items.length)
})

// Interleave ranked sources on Home. In a library only that library's items can participate.
const recommendations = computed(() => {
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
    props.section.rendered_list_guid || loaded.value.list?.guid || props.section.config?.list_guid,
)
const sectionTitle = computed(() => {
  if (loaded.value.list) return getListName(loaded.value.list)
  return props.section.title
})

function rowFilters(scope) {
  const filters = props.section.config?.filters
  return { ...filters, ...scope, media_type: props.mediaType || filters?.media_type }
}

async function loadFromGuid(guid, config, mediaType) {
  const items = await sectionListItems(guid, mediaType, config.max_items)
  const f = config.filters || {}
  return items.filter((item) => {
    if (f.has_poster === true && !item.poster_path) return false
    if (f.has_poster === false && item.poster_path) return false
    if (f.has_description === true && !item.description) return false
    if (f.has_description === false && item.description) return false
    return getPosterUrl(item)
  })
}

async function loadLists(config, mediaType, isCurrent) {
  if (prefix.value) {
    // Use the exact source before applying the row limit. The prefix is shared by all libraries.
    const scoped = forYou.value && mediaType
    const lists = scoped
      ? [await sectionListBySource(prefix.value + mediaType.toLowerCase())].filter(Boolean)
      : await findSectionLists({
          owner: 'me',
          update_source_prefix: prefix.value,
          per_page: Math.max(1, Math.min(SECTION_LIMITS.max_rows, Number(config.max_rows) || 3)),
        })
    const result = []
    for (const list of lists) {
      if (!isCurrent()) break
      try {
        const items = await loadFromGuid(list.guid, config, mediaType)
        if (items.length) result.push({ ...list, items })
      } catch (error) {
        logger.error('Error loading prefix list items:', error)
      }
    }
    return { lists: result }
  }

  let list
  if (config.list_guid) {
    try {
      list = await sectionListByGuid(config.list_guid)
    } catch (error) {
      logger.warn('Failed to load list metadata', error)
    }
  } else if (config.list_update_source) {
    list = await sectionListBySource(config.list_update_source)
  }
  const guid = config.list_guid || list?.guid
  if (!guid || !isCurrent()) return {}
  return { list, items: await loadFromGuid(guid, config, mediaType) }
}

watch(
  () => [
    props.mediaType,
    props.section.config,
    props.section.rendered_items,
    props.section.rendered_prefix_lists,
  ],
  async (_, __, onCleanup) => {
    loaded.value = {}
    loading.value = false
    const rendered = prefix.value
      ? props.section.rendered_prefix_lists
      : props.section.rendered_items
    if (rendered != null) return

    let current = true
    onCleanup(() => {
      current = false
    })
    loading.value = true
    try {
      const result = await loadLists(props.section.config || {}, props.mediaType, () => current)
      if (current) loaded.value = result
    } catch (error) {
      logger.error('Error loading list items:', error)
    } finally {
      if (current) loading.value = false
    }
  },
  { immediate: true },
)
</script>
