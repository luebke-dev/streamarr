<template>
  <q-dialog
    :model-value="modelValue"
    @update:model-value="$emit('update:modelValue', $event)"
    persistent
  >
    <q-card class="section-config column no-wrap">
      <q-card-section>
        <div class="text-h6">
          {{ section ? $t('pageLayouts.editSection') : $t('pageLayouts.addSection') }}
        </div>
      </q-card-section>

      <q-card-section class="col-auto q-pt-none scroll"
        ><div class="q-gutter-md">
          <q-select
            v-model="form.section_type"
            :label="$t('pageLayouts.sectionType')"
            :options="sectionOptions.sectionTypeOptions"
            emit-value
            map-options
            outlined
            dense
            :disable="!!section"
          />

          <q-input
            v-if="
              form.section_type !== 'all_genres' &&
              !(
                form.section_type === 'list' &&
                form.config.list_update_source_prefix === 'rec:because:'
              )
            "
            v-model.trim="form.title"
            maxlength="200"
            :label="$t('pageLayouts.sectionTitle')"
            outlined
            dense
            clearable
          />

          <component
            :is="activeConfigComponent"
            :key="form.section_type"
            v-if="activeConfigComponent"
            :section-type="form.section_type"
            :config="form.config"
            :options="sectionOptions"
            :genre-options="genreOptions"
            :list-options="listOptions"
            :platform-options="platformOptions"
          />
          <div v-if="invalid" role="alert" class="text-negative text-caption">{{ t(invalid) }}</div>
        </div>
      </q-card-section>

      <q-card-actions align="right">
        <q-btn
          flat
          no-caps
          :label="$t('common.cancel')"
          @click="$emit('update:modelValue', false)"
        />
        <q-btn color="primary" no-caps :label="$t('common.apply')" @click="save" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { createSectionConfigOptions } from './sectionConfigRegistry'
import { getSectionConfigForm, getSectionDefaultConfig } from './sectionRegistry'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  section: { type: Object, default: null },
  mediaType: { type: String, default: null },
  sections: { type: Array, default: () => [] },
  genreOptions: { type: Array, default: () => [] },
  listOptions: { type: Array, default: () => [] },
  platformOptions: { type: Array, default: () => [] },
  libraries: { type: Array, default: () => [] },
})

const emit = defineEmits(['update:modelValue', 'save'])
const { t } = useI18n()

const defaultForm = () => ({
  section_type: 'hero_carousel',
  title: '',
  config: getSectionDefaultConfig('hero_carousel'),
})
const form = ref(defaultForm())
const invalid = ref('')
const sectionOptions = computed(() => createSectionConfigOptions(t, props))
const activeConfigComponent = computed(() => getSectionConfigForm(form.value.section_type))

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    invalid.value = ''
    if (props.section) {
      form.value = {
        section_type: props.section.section_type,
        title: props.section.title || '',
        config: {
          ...getSectionDefaultConfig(props.section.section_type),
          ...JSON.parse(JSON.stringify(props.section.config || {})),
        },
      }
      ensureFilters()
    } else {
      form.value = defaultForm()
    }
  },
  { immediate: true },
)

watch(
  () => form.value.section_type,
  (sectionType, previousType) => {
    if (!props.modelValue || props.section || !sectionType || sectionType === previousType) return
    invalid.value = ''
    form.value.config = getSectionDefaultConfig(sectionType)
    ensureFilters()
  },
)

function ensureFilters() {
  if (form.value.config && !form.value.config.filters) {
    form.value.config.filters = {}
  }
}

function cleanConfig(config) {
  const cleaned = { ...config }
  if (cleaned.filters) {
    const filters = {}
    for (const [key, value] of Object.entries(cleaned.filters)) {
      if (value !== null && value !== undefined && value !== '') {
        filters[key] = value
      }
    }
    cleaned.filters = Object.keys(filters).length > 0 ? filters : undefined
  }
  for (const [key, value] of Object.entries(cleaned)) {
    if (value === null || value === undefined || value === '') {
      delete cleaned[key]
    }
  }
  return cleaned
}

function save() {
  const { section_type: type, title } = form.value
  const config = cleanConfig(form.value.config)
  const hero = type === 'hero_carousel'
  if (hero && config.source_type !== 'list') {
    delete config.list_guid
    delete config.list_update_source
  }
  if (hero && config.source_type !== 'dynamic_search') delete config.filters
  if (config.filters?.media_type && config.filters.media_type !== 'GAMES')
    delete config.filters.platform_id
  if (
    (type === 'genre' && !config.genre_id) ||
    ((type === 'list' || (hero && config.source_type === 'list')) &&
      !config.list_guid &&
      !config.list_update_source &&
      !config.list_update_source_prefix)
  ) {
    invalid.value = 'pageLayouts.chooseSource'
    return
  }
  const limits = { max_items: 100, max_items_per_genre: 50, max_rows: 20 }
  const { year_from: from, year_to: to } = config.filters || {}
  if (
    Object.entries(limits).some(
      ([field, max]) =>
        config[field] != null &&
        (!Number.isInteger(config[field]) || config[field] < 1 || config[field] > max),
    ) ||
    [from, to].some(
      (year) => year != null && (!Number.isInteger(year) || year < 1900 || year > 2100),
    ) ||
    (from != null && to != null && from > to)
  ) {
    invalid.value = 'pageLayouts.invalidValues'
    return
  }
  emit('save', { section_type: type, title: title?.trim() || null, config })
}
</script>

<style scoped>
.section-config {
  width: min(560px, calc(100vw - 24px));
  max-width: calc(100vw - 24px);
  max-height: 90dvh;
}
.section-config > .scroll {
  flex-shrink: 1;
  min-height: 0;
}
</style>
