<template>
  <q-card class="q-mb-lg" flat bordered>
    <q-card-section>
      <q-select
        v-model="selected"
        :label="t('pageLayouts.page')"
        :options="pages"
        option-value="type"
        option-label="title"
        emit-value
        map-options
        outlined
        dense
      >
        <template #prepend><q-icon :name="page.icon" size="sm" /></template>
        <template #option="{ itemProps, opt }">
          <q-item v-bind="itemProps">
            <q-item-section avatar><q-icon :name="opt.icon" /></q-item-section>
            <q-item-section>{{ opt.title }}</q-item-section>
            <q-item-section v-if="drafts[opt.type]?.dirty" side>
              <q-icon
                name="mdi-circle-small"
                size="md"
                color="primary"
                :aria-label="t('pageLayouts.unsaved')"
              />
            </q-item-section>
          </q-item>
        </template>
      </q-select>
    </q-card-section>

    <q-linear-progress v-if="draft.loading" indeterminate />
    <q-banner v-if="draft.error" class="text-negative" role="alert">
      {{ t('settings.homeError') }}
      <template v-if="!draft.loaded" #action>
        <q-btn flat no-caps :label="t('common.retry')" @click="loadPage()" />
      </template>
    </q-banner>
    <template v-if="draft.loaded && !draft.loading">
      <q-list separator>
        <q-item v-for="(row, i) in draft.rows" :key="row.guid" class="section-row">
          <q-item-section>
            <q-checkbox
              class="section-label"
              :model-value="row.is_enabled"
              :aria-label="row.title || rowLabel(row)"
              :disable="draft.saving"
              @update:model-value="(enabled) => changeRow(i, { is_enabled: enabled })"
            >
              <span>{{ row.title || rowLabel(row) }}</span>
              <span v-if="row.title" class="block text-caption text-grey-5">
                {{ getSectionLabel(row.section_type, t) }}
              </span>
            </q-checkbox>
          </q-item-section>
          <q-item-section side>
            <div class="row no-wrap">
              <q-btn
                flat
                round
                dense
                icon="mdi-chevron-up"
                :aria-label="t('pageLayouts.moveUp')"
                :disable="draft.saving || i === 0"
                @click="move(i, -1)"
              />
              <q-btn
                flat
                round
                dense
                icon="mdi-chevron-down"
                :aria-label="t('pageLayouts.moveDown')"
                :disable="draft.saving || i === draft.rows.length - 1"
                @click="move(i, 1)"
              />
              <q-btn
                flat
                round
                dense
                icon="mdi-tune"
                :aria-label="t('pageLayouts.editSection')"
                :disable="draft.saving"
                @click="openDialog(row)"
              />
              <q-btn
                flat
                round
                dense
                icon="mdi-delete-outline"
                :aria-label="t('pageLayouts.removeSection')"
                :disable="draft.saving"
                @click="remove(i)"
              />
            </div>
          </q-item-section>
        </q-item>
      </q-list>
      <q-card-section class="q-py-sm">
        <q-btn
          flat
          no-caps
          color="primary"
          icon="mdi-plus"
          :label="t('pageLayouts.addSection')"
          :disable="draft.saving || draft.rows.length >= 32"
          @click="openDialog(null)"
        />
        <p v-if="!valid" class="q-mt-sm q-mb-none text-caption" role="status">
          {{ t('pageLayouts.enableOne') }}
        </p>
      </q-card-section>
      <q-separator />
      <q-card-actions align="right">
        <span v-if="draft.saved" role="status" class="text-positive q-mr-sm">{{
          t('common.saved')
        }}</span>
        <q-btn
          flat
          no-caps
          :disable="draft.saving"
          :label="t('common.reset')"
          @click="loadPage(true)"
        />
        <q-btn
          color="primary"
          no-caps
          :loading="draft.saving"
          :disable="!draft.dirty || !valid"
          :label="t('common.save')"
          @click="save"
        />
      </q-card-actions>
    </template>
  </q-card>

  <SectionConfigDialog
    v-if="dialog"
    v-model="dialog"
    :section="editing"
    :media-type="mediaType"
    :sections="draft.rows"
    :libraries="libraries"
    :genre-options="genreOptions"
    :list-options="listOptions"
    :platform-options="platformOptions"
    @save="applySection"
  />
</template>

<script setup>
import { computed, defineAsyncComponent, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { useSettingsStore } from 'src/features/settings/settings'
import { libraryPages } from 'src/features/library/home/libraryPages'
import { pageDefinition, savePageSections } from 'src/features/library/home/homeSections'
import { useLayoutOptions } from 'src/features/library/home/useLayoutOptions'
import { getSectionLabel } from 'src/features/library/sections/sectionRegistry'

const SectionConfigDialog = defineAsyncComponent(
  () => import('src/features/library/sections/SectionConfigDialog.vue'),
)
const { t } = useI18n()
const auth = useAuthStore()
const settings = useSettingsStore()
const libraries = computed(() => libraryPages(settings, auth.user?.allowed_libraries, t))
const pages = computed(() => [
  { type: 'home', title: t('home'), icon: 'mdi-home-outline' },
  ...libraries.value,
])
const selected = ref('home')
const page = computed(
  () => pages.value.find(({ type }) => type === selected.value) ?? pages.value[0],
)
const mediaType = computed(() => (page.value.type === 'home' ? null : page.value.type))

// Keep drafts independent, even when two pages inherit the same default rows.
const drafts = reactive({})
const draft = computed(() => drafts[page.value.type])
const valid = computed(() => draft.value.rows.some((row) => row.is_enabled))
const dialog = ref(false)
const editing = ref(null)
const { genreOptions, listOptions, platformOptions, loadReferenceData } = useLayoutOptions()

watch(
  () => page.value.type,
  (id) => {
    dialog.value = false
    if (!drafts[id]) {
      drafts[id] = { rows: [] }
      void loadPage()
    }
  },
  { immediate: true, flush: 'sync' },
)

async function loadPage(defaults = false) {
  const target = draft.value
  target.loading = true
  target.saved = target.error = false
  try {
    target.rows = await pageDefinition(mediaType.value, defaults)
    target.reset = target.dirty = defaults
    target.loaded = true
  } catch {
    target.error = true
  } finally {
    target.loading = false
  }
}

function changed() {
  draft.value.dirty = true
  draft.value.saved = draft.value.error = draft.value.reset = false
}

function rowLabel(row) {
  const prefix = row.config?.list_update_source_prefix
  if (prefix === 'rec:for_you:') return t('pageLayouts.forYou')
  if (prefix === 'rec:because:') return t('pageLayouts.because')
  return getSectionLabel(row.section_type, t)
}

function changeRow(i, fields) {
  Object.assign(draft.value.rows[i], fields)
  changed()
}

function move(i, delta) {
  const rows = draft.value.rows
  rows.splice(i + delta, 0, rows.splice(i, 1)[0])
  changed()
}

function remove(i) {
  draft.value.rows.splice(i, 1)
  changed()
}

function openDialog(row) {
  editing.value = row
  dialog.value = true
  void loadReferenceData()
}

function applySection(fields) {
  const rows = draft.value.rows
  if (editing.value) {
    Object.assign(editing.value, fields)
  } else {
    rows.push({ ...fields, guid: crypto.randomUUID(), is_enabled: true })
  }
  dialog.value = false
  changed()
}

async function save() {
  const target = draft.value
  if (!target.dirty || !valid.value || target.saving) return
  target.saving = true
  target.error = false
  try {
    await savePageSections(mediaType.value, target.reset ? null : target.rows)
    target.dirty = false
    target.saved = true
  } catch {
    target.error = true
  } finally {
    target.saving = false
  }
}
</script>

<style scoped>
.section-row {
  padding: 8px;
}
.section-row .q-item__section--side {
  padding-left: 4px;
}
.section-label {
  overflow-wrap: anywhere;
}
.section-label :deep(.q-checkbox__label) {
  min-width: 0;
}
</style>
