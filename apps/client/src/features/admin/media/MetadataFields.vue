<template>
  <div v-if="!fields.length && loading" class="row justify-center q-pa-md">
    <q-spinner color="primary" size="24px" />
  </div>
  <form v-else @submit.prevent="save">
    <q-select
      v-if="fields.length"
      :model-value="language"
      :options="languages"
      :disable="saving || dirty || loading"
      :loading="loading"
      :label="t('metadataEditor.version')"
      emit-value
      map-options
      dense
      dark
      outlined
      options-dense
      @update:model-value="load"
    />
    <p v-if="fields.length" class="text-caption text-grey-5 q-my-sm">
      {{ t(language ? 'metadataEditor.languageHint' : 'metadataEditor.lockHint') }}
    </p>
    <div v-for="group in groups" :key="group.name" class="field-grid">
      <div v-if="group.name && group.fields.length" class="wide text-subtitle2 q-mt-md q-mb-sm">
        {{ t('metadataEditor.' + group.name) }}
      </div>
      <div
        v-for="field in group.fields"
        :key="language + field.key"
        :class="{ wide: field.kind === 'textarea' }"
        class="row items-start no-wrap q-mb-md"
      >
        <q-item
          v-if="artwork(field)"
          clickable
          class="col q-pa-none rounded-borders"
          :disable="disabled || dirty"
          @click="emit('edit-artwork', field.kind)"
        >
          <q-item-section avatar>
            <q-img v-if="image(field)" :src="image(field)" fit="contain" class="metadata-image" />
            <q-icon v-else name="mdi-image-outline" color="grey-5" />
          </q-item-section>
          <q-item-section>{{ label(field) }}</q-item-section>
          <q-item-section side><q-icon name="mdi-pencil-outline" size="18px" /></q-item-section>
        </q-item>
        <q-select
          v-else-if="field.kind === 'list'"
          :model-value="current(field)"
          :label="label(field)"
          :disable="disabled"
          class="col"
          outlined
          dense
          dark
          multiple
          use-chips
          use-input
          behavior="menu"
          hide-dropdown-icon
          new-value-mode="add-unique"
          :input-debounce="0"
          @input-value="tagInput[field.key] = $event"
          @blur="commitTag(field)"
          @update:model-value="edit(field, $event)"
        />
        <q-input
          v-else
          :model-value="current(field)"
          :label="label(field)"
          :type="field.kind"
          :min="field.kind === 'number' ? 0 : undefined"
          :max="field.maximum ?? undefined"
          :maxlength="field.kind === 'text' ? 500 : undefined"
          :stack-label="field.kind === 'date'"
          :autogrow="field.kind === 'textarea'"
          :disable="disabled"
          class="col"
          outlined
          dense
          dark
          @update:model-value="edit(field, $event)"
        />
        <q-btn
          flat
          round
          class="q-ml-sm"
          :aria-pressed="locked(field)"
          :aria-label="lockAction(field)"
          :icon="locked(field) ? 'mdi-lock' : 'mdi-lock-open-outline'"
          :color="locked(field) ? 'primary' : 'grey-5'"
          :disable="disabled"
          @click="locks[field.key] = !locked(field)"
        >
          <q-tooltip>{{ lockAction(field) }}</q-tooltip>
        </q-btn>
      </div>
    </div>
    <div v-if="error" role="alert" class="text-negative q-mb-sm">
      {{ t('common.actionFailed') }}
      <q-btn v-if="!fields.length" flat no-caps :label="t('common.retry')" @click="load()" />
    </div>
    <div v-if="dirty" class="metadata-actions row justify-end q-gutter-sm q-pb-sm">
      <q-btn flat no-caps :label="t('common.discard')" :disable="disabled" @click="load()" />
      <q-btn
        color="primary"
        no-caps
        :label="t('common.save')"
        :disable="!valid || loading"
        :loading="saving"
        type="submit"
      />
    </div>
  </form>
</template>

<script setup>
import { computed, ref, toRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { useMediaHelpers } from 'src/features/library/details/useMediaHelpers'
import { useMetadataEditor } from './useMetadataEditor'

const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['media-updated', 'edit-artwork'])
const { t } = useI18n()
const { getPosterUrl, getBackdropUrl } = useMediaHelpers()
const {
  language,
  languages,
  fields,
  current,
  locked,
  edit,
  locks,
  valid,
  dirty,
  saving,
  loading,
  error,
  load,
  save,
} = useMetadataEditor(toRef(props, 'item'), () => emit('media-updated'))
const disabled = computed(() => saving.value || loading.value)
const artwork = ({ kind }) => kind === 'poster' || kind === 'backdrop'
const image = ({ kind }) =>
  kind === 'poster' ? getPosterUrl(props.item) : getBackdropUrl(props.item)
const groups = computed(() => [
  { name: '', fields: fields.value.filter((f) => !artwork(f) && !f.attribute) },
  { name: 'artwork', fields: fields.value.filter(artwork) },
  { name: 'more', fields: fields.value.filter((f) => f.attribute) },
])
const label = ({ key }) => {
  if (key === 'description' && props.item.media_type === 'GAMES') return t('metadataEditor.story')
  return t('metadataEditor.fields.' + key)
}
const lockAction = (field) =>
  t(locked(field) ? 'metadataEditor.unlockField' : 'metadataEditor.lockField', {
    field: label(field),
  })
const tagInput = ref({})
function commitTag(field) {
  const tag = tagInput.value[field.key]?.trim()
  if (tag) edit(field, [...current(field), tag])
  tagInput.value[field.key] = ''
}
</script>

<style scoped>
.field-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 430px), 1fr));
  column-gap: 24px;
}
.wide {
  grid-column: 1 / -1;
}
.metadata-image {
  width: 52px;
  height: 48px;
}
.metadata-actions {
  position: sticky;
  bottom: 0;
  z-index: 1;
  background: var(--q-dark, #121212);
  border-top: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 0 0 6px 6px;
  padding-right: 8px;
}
</style>
