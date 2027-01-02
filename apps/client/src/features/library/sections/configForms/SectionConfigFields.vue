<template>
  <q-select
    v-if="hero"
    v-model="config.source_type"
    :label="$t('pageLayouts.sourceType')"
    :options="options.carouselSourceOptions"
    emit-value
    map-options
    outlined
    dense
  />
  <q-select
    v-if="sectionType === 'genre'"
    v-model="config.genre_id"
    :label="$t('pageLayouts.genre')"
    :options="genreOptions"
    emit-value
    map-options
    outlined
    dense
    :rules="[(val) => !!val || $t('validation.required')]"
  />
  <q-select
    v-if="!options.library && sectionType === 'continue_watching'"
    v-model="config.content_type"
    :label="$t('pageLayouts.contentType')"
    :options="options.contentTypeOptions"
    emit-value
    map-options
    outlined
    dense
    clearable
  />
  <q-select
    v-if="!options.library && ['latest_items', 'trailers'].includes(sectionType)"
    v-model="config.media_type"
    :label="$t('pageLayouts.mediaType')"
    :options="options.mediaTypeOptions"
    emit-value
    map-options
    outlined
    dense
    clearable
  />
  <q-input
    v-if="sectionType === 'trailers'"
    v-model="config.search_term"
    :label="$t('pageLayouts.trailerSearchTerm')"
    outlined
    dense
    clearable
  />
  <ListSourceFields
    v-if="sectionType === 'list' || (hero && config.source_type === 'list')"
    v-model:list-guid="config.list_guid"
    v-model:update-source="config.list_update_source"
    v-model:prefix="config.list_update_source_prefix"
    :multiple-rows="!hero"
    :list-options="listOptions"
  />
  <q-input
    v-if="
      sectionType === 'list' &&
      config.list_update_source_prefix &&
      config.list_update_source_prefix !== 'rec:for_you:'
    "
    v-model.number="config.max_rows"
    :label="options.labels.maxRows"
    type="number"
    outlined
    dense
    :min="1"
    :max="SECTION_LIMITS.max_rows"
  />
  <template
    v-if="sectionType === 'dynamic_search' || (hero && config.source_type === 'dynamic_search')"
  >
    <div class="text-subtitle2 q-mb-xs">{{ $t('pageLayouts.filters') }}</div>
    <MediaFiltersForm
      :filters="config.filters"
      :options="options"
      :genre-options="genreOptions"
      :platform-options="platformOptions"
      :mode="hero ? 'search' : 'full'"
    />
  </template>
  <q-input
    v-if="limitField"
    v-model.number="config[limitField]"
    :label="
      $t(limitField === 'max_items' ? 'pageLayouts.maxItems' : 'pageLayouts.maxItemsPerGenre')
    "
    :placeholder="hero ? (options.library ? '10' : '20') : undefined"
    type="number"
    outlined
    dense
    :min="1"
    :max="SECTION_LIMITS[limitField]"
  />
  <q-expansion-item
    v-if="['genre', 'all_genres', 'list'].includes(sectionType)"
    :label="$t('pageLayouts.filters')"
    icon="mdi-filter"
    dense
    header-class="text-grey-4"
  >
    <MediaFiltersForm
      :filters="config.filters"
      :options="options"
      :platform-options="platformOptions"
      mode="availability"
      class="q-pa-sm"
    />
  </q-expansion-item>
</template>

<script setup>
import { computed } from 'vue'
import { SECTION_LIMITS, sectionRegistry } from '../sectionRegistry'
import ListSourceFields from './ListSourceFields.vue'
import MediaFiltersForm from './MediaFiltersForm.vue'

const props = defineProps({
  sectionType: { type: String, required: true },
  options: { type: Object, required: true },
  genreOptions: { type: Array, required: true },
  listOptions: { type: Array, required: true },
  platformOptions: { type: Array, required: true },
})
const config = defineModel('config', { type: Object, required: true })
const hero = computed(() => props.sectionType === 'hero_carousel')
const limitField = computed(() => {
  if (props.sectionType === 'all_genres') return 'max_items_per_genre'
  if (hero.value || sectionRegistry[props.sectionType]?.defaultConfig.max_items) return 'max_items'
  return null
})
</script>
