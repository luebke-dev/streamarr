<template>
  <q-select
    v-model="config.source_type"
    :label="$t('pageLayouts.sourceType')"
    :options="options.carouselSourceOptions"
    emit-value
    map-options
    outlined
    dense
  />
  <q-input
    v-model.number="config.max_items"
    :label="$t('pageLayouts.maxItems')"
    :placeholder="options.library ? '10' : '20'"
    type="number"
    outlined
    dense
    :min="1"
    :max="100"
  />
  <template v-if="config.source_type === 'list'">
    <ListSourceFields
      v-model:list-guid="config.list_guid"
      v-model:update-source="config.list_update_source"
      :list-options="listOptions"
    />
  </template>
  <template v-if="config.source_type === 'dynamic_search'">
    <div class="text-subtitle2 q-mb-xs">{{ $t('pageLayouts.filters') }}</div>
    <MediaFiltersForm
      :filters="config.filters"
      :options="options"
      :genre-options="genreOptions"
      :platform-options="platformOptions"
      mode="search"
    />
  </template>
</template>

<script setup>
import ListSourceFields from './ListSourceFields.vue'
import { computed } from 'vue'
import MediaFiltersForm from './MediaFiltersForm.vue'

const props = defineProps({
  config: {
    type: Object,
    required: true,
  },
  options: {
    type: Object,
    required: true,
  },
  genreOptions: {
    type: Array,
    default: () => [],
  },
  listOptions: {
    type: Array,
    default: () => [],
  },
  platformOptions: {
    type: Array,
    default: () => [],
  },
})

const config = computed(() => props.config)
</script>
