<template>
  <div class="q-gutter-md">
    <q-select
      v-if="search && !options.library"
      v-model="filtersModel.media_type"
      :label="$t('pageLayouts.mediaType')"
      :options="options.mediaTypeOptions"
      emit-value
      map-options
      outlined
      dense
      clearable
    />
    <q-select
      v-if="search"
      v-model="filtersModel.genre_id"
      :label="$t('pageLayouts.genre')"
      :options="genreOptions"
      emit-value
      map-options
      outlined
      dense
      clearable
    />
    <q-select
      v-if="showPlatform"
      v-model="filtersModel.platform_id"
      :label="$t('pageLayouts.platform')"
      :options="platformOptions"
      emit-value
      map-options
      outlined
      dense
      clearable
    />
    <div class="row q-col-gutter-sm">
      <div class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.availability"
          :label="$t('pageLayouts.availabilityLabel')"
          :options="options.availabilityOptions"
          emit-value
          map-options
          outlined
          dense
          clearable
        />
      </div>
      <div class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.has_poster"
          :label="$t('pageLayouts.hasPoster')"
          :options="options.booleanOptions"
          emit-value
          map-options
          outlined
          dense
          clearable
        />
      </div>
    </div>
    <div class="row q-col-gutter-sm">
      <div v-if="full" class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.has_backdrop"
          :label="options.labels.hasBackdrop"
          :options="options.booleanOptions"
          emit-value
          map-options
          outlined
          dense
          clearable
        />
      </div>
      <div class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.has_description"
          :label="$t('pageLayouts.hasDescription')"
          :options="options.booleanOptions"
          emit-value
          map-options
          outlined
          dense
          clearable
        />
      </div>
    </div>
    <div v-if="full" class="row q-col-gutter-sm">
      <div class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.is_favorite"
          :label="options.labels.favoriteState"
          :options="options.favoriteStateOptions"
          emit-value
          map-options
          outlined
          dense
          clearable
        />
      </div>
      <div class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.is_played"
          :label="options.labels.playedState"
          :options="options.playedStateOptions"
          emit-value
          map-options
          outlined
          dense
          clearable
        />
      </div>
    </div>
    <div v-if="full" class="row q-col-gutter-sm">
      <div class="col-12 col-sm-4">
        <q-input
          v-model="filtersModel.studio_name"
          :label="options.labels.studio"
          outlined
          dense
          clearable
        />
      </div>
      <div class="col-12 col-sm-4">
        <q-input
          v-model="filtersModel.container"
          :label="options.labels.container"
          outlined
          dense
          clearable
        />
      </div>
      <div class="col-12 col-sm-4">
        <q-input
          v-model="filtersModel.content_rating"
          :label="options.labels.contentRating"
          outlined
          dense
          clearable
        />
      </div>
    </div>
    <div v-if="search" class="row q-col-gutter-sm">
      <div class="col-12 col-sm-6">
        <q-input
          v-model.number="filtersModel.year_from"
          :label="$t('pageLayouts.yearFrom')"
          type="number"
          outlined
          dense
        />
      </div>
      <div class="col-12 col-sm-6">
        <q-input
          v-model.number="filtersModel.year_to"
          :label="$t('pageLayouts.yearTo')"
          type="number"
          outlined
          dense
        />
      </div>
    </div>
    <div v-if="search" class="row q-col-gutter-sm">
      <div class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.sort_by"
          :label="$t('pageLayouts.sortBy')"
          :options="options.sortByOptions"
          emit-value
          map-options
          outlined
          dense
          clearable
        />
      </div>
      <div class="col-12 col-sm-6">
        <q-select
          v-model="filtersModel.sort_order"
          :label="$t('pageLayouts.sortOrder')"
          :options="options.sortOrderOptions"
          emit-value
          map-options
          outlined
          dense
        />
      </div>
    </div>
    <q-input
      v-if="search"
      v-model="filtersModel.query"
      :label="$t('pageLayouts.searchQuery')"
      outlined
      dense
      clearable
    />
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  filters: {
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
  platformOptions: {
    type: Array,
    default: () => [],
  },
  mode: {
    type: String,
    default: 'full',
  },
})

// The dialog owns an isolated draft. Bind to that copy without two deep watchers.
const filtersModel = computed(() => props.filters)

const search = computed(() => props.mode !== 'availability')
const full = computed(() => props.mode === 'full')
const showPlatform = computed(
  () => props.options.games && (!props.filters.media_type || props.filters.media_type === 'GAMES'),
)
</script>
