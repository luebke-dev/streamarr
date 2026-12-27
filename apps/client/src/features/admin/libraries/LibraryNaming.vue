<template>
  <div class="settings-panel">
    <div class="panel-header">
      <h2>
        <q-icon class="admin-glyph" name="mdi-rename-box-outline" size="22px" />{{
          t('adminLibrary.namingSettings')
        }}
      </h2>
      <q-btn
        flat
        dense
        no-caps
        icon="mdi-restore"
        :disable="busy"
        :label="t('adminLibrary.resetToDefaults')"
        @click="restore"
      />
    </div>
    <div class="fields q-mt-md">
      <q-input
        v-for="(_, key) in schema.defaults"
        :key="key"
        :ref="(input) => (inputs[key] = input)"
        v-model="values[key]"
        :label="fieldLabel(key)"
        :class="{ full: key.endsWith('file') }"
        :disable="busy"
        dense
        outlined
        autogrow
        type="textarea"
        rows="1"
        @keydown.enter.prevent
      >
        <template #append v-if="schema.variables?.length">
          <q-btn
            flat
            round
            dense
            icon="mdi-code-braces"
            :aria-label="t('adminLibrary.insertVariable', { field: fieldLabel(key) })"
            :disable="busy"
            @mousedown.prevent
            @click="showVariables(key)"
          >
            <q-tooltip>{{ t('adminLibrary.availableVariables') }}</q-tooltip>
          </q-btn>
        </template>
      </q-input>
      <q-select
        v-model="values.colon_replacement"
        outlined
        dense
        emit-value
        map-options
        :options="replacements"
        :label="t('adminLibrary.colonReplacement')"
        :disable="busy"
      />
      <q-toggle
        v-model="values.replace_illegal_characters"
        :label="t('adminLibrary.replaceIllegalCharacters')"
        :disable="busy"
        class="self-center"
      />
    </div>
    <q-dialog v-model="choosing" @hide="focusField">
      <q-card class="admin-card variables">
        <q-card-section class="row items-center">
          <div class="col text-subtitle1 text-weight-medium">
            {{ t('adminLibrary.availableVariables') }}
          </div>
          <q-btn flat dense round icon="mdi-close" :aria-label="t('common.close')" v-close-popup />
        </q-card-section>
        <q-separator />
        <q-list class="scroll" separator>
          <q-item
            v-for="variable in schema.variables"
            :key="variable.name"
            clickable
            @click="insert(variable.name)"
          >
            <q-item-section>
              <q-item-label
                ><code>{{ '{' + variable.name + '}' }}</code></q-item-label
              >
              <q-item-label caption>{{ variable.description }}</q-item-label>
              <q-item-label v-if="variable.example" caption
                >{{ t('adminLibrary.example') }} · {{ variable.example }}</q-item-label
              >
            </q-item-section>
            <q-item-section side><q-icon name="mdi-plus" /></q-item-section>
          </q-item>
        </q-list>
      </q-card>
    </q-dialog>
  </div>
  <div class="settings-panel path-preview" aria-live="polite">
    <div class="row items-center q-gutter-x-sm">
      <h3 class="q-ma-none">{{ t('adminLibrary.preview') }}</h3>
      <q-spinner v-if="pending" size="16px" />
    </div>
    <div v-if="failed" class="text-warning" role="alert">
      {{ t('adminLibrary.previewError') }}
      <q-btn flat no-caps :label="t('common.retry')" @click="retry++" />
    </div>
    <code v-else>{{ path }}</code>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { previewNaming } from './libraryAdminService'

const props = defineProps({
  library: { type: String, required: true },
  schema: { type: Object, required: true },
  busy: Boolean,
})
const values = defineModel({ type: Object, required: true })
const { t } = useI18n()
const fields = {
  folder: 'folderTemplate',
  file: 'fileTemplate',
  series_folder: 'seriesFolderTemplate',
  season_folder: 'seasonFolderTemplate',
  episode_file: 'episodeFile',
  author_folder: 'authorFolder',
  book_file: 'bookFile',
}
function fieldLabel(key) {
  return fields[key] ? t('adminLibrary.' + fields[key]) : key.replaceAll('_', ' ')
}
const replacements = computed(() => [
  { label: t('adminLibrary.colonSpace'), value: ' ' },
  { label: t('adminLibrary.colonDash'), value: ' -' },
  { label: t('adminLibrary.colonSpacedDash'), value: ' - ' },
  { label: t('adminLibrary.colonDelete'), value: '' },
])
function restore() {
  const { defaults, options } = props.schema
  values.value = {
    ...values.value,
    ...defaults,
    replace_illegal_characters: options.replace_illegal_characters,
    colon_replacement: options.colon_replacement,
  }
}

const choosing = ref(false)
const inputs = {}
let field, start, end
function showVariables(key) {
  const input = inputs[key].nativeEl
  field = key
  const editing = document.activeElement === input
  start = editing ? input.selectionStart : input.value.length
  end = editing ? input.selectionEnd : start
  choosing.value = true
}
function insert(name) {
  const text = values.value[field] || ''
  const token = '{' + name + '}'
  values.value[field] = text.slice(0, start) + token + text.slice(end)
  start += token.length
  end = start
  choosing.value = false
}
function focusField() {
  const input = inputs[field]?.nativeEl
  input?.focus()
  input?.setSelectionRange(start, end)
}

const path = ref('')
const failed = ref(false)
const pending = ref(false)
const retry = ref(0)
watch(
  [values, retry],
  ([templates], _, onCleanup) => {
    failed.value = false
    pending.value = true
    path.value = ''
    let stale = false
    const timer = setTimeout(async () => {
      try {
        const result = await previewNaming(props.library, templates)
        if (stale) return
        path.value =
          result.full_path ||
          [result.folder, result.season_folder, result.file].filter(Boolean).join('/')
        failed.value = !path.value
      } catch {
        if (!stale) failed.value = true
      } finally {
        if (!stale) pending.value = false
      }
    }, 300)
    onCleanup(() => {
      stale = true
      clearTimeout(timer)
    })
  },
  { deep: true, immediate: true },
)
</script>

<style scoped>
.variables {
  width: min(520px, 92vw);
  display: flex;
  flex-direction: column;
  overflow-wrap: anywhere;
}
.variables .q-list {
  min-height: 0;
  overflow-y: auto;
}
.path-preview code {
  display: block;
  overflow-wrap: anywhere;
  color: #c7d4e4;
}
</style>
