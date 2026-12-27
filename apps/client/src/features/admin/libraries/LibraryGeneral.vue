<template>
  <div class="settings-panel">
    <div class="panel-header">
      <h2 class="col">
        <q-icon
          class="admin-glyph"
          :style="{ '--icon-tone': libraryColor(library) }"
          name="mdi-folder-outline"
          size="22px"
        />
        {{ t('adminLibrary.enableLibrary') }}
      </h2>
      <q-toggle
        v-model="values.enable_library"
        :disable="busy"
        :aria-label="t('adminLibrary.enableLibrary')"
        dense
      />
    </div>
    <q-input
      v-model="values.library_path"
      outlined
      dense
      class="q-mt-md"
      :disable="busy"
      :label="t('adminLibrary.libraryPath')"
      :hint="t('adminLibrary.libraryPathHint')"
      lazy-rules
      :rules="[
        (path) => !!path || t('adminLibrary.libraryPathRequired'),
        (path) => isLibraryPath(path) || t('setupGuide.invalidLibraryPath'),
      ]"
    />
    <div v-if="library === 'shows'" class="switch-list q-mt-sm">
      <q-toggle
        v-model="values.hide_season_zero"
        dense
        left-label
        :disable="busy"
        :label="t('adminLibrary.hideSeasonZero')"
      />
    </div>
  </div>
  <div v-if="video || library === 'music'" class="settings-panel">
    <div class="panel-header">
      <h2>
        <q-icon name="mdi-cloud-download-outline" class="admin-glyph" size="22px" />
        {{ t('adminMenu.downloads') }}
      </h2>
    </div>
    <div class="switch-list">
      <q-toggle
        v-model="values.enable_on_demand_downloads"
        dense
        left-label
        :disable="busy"
        :aria-label="t('adminLibrary.enableOnDemandDownloads')"
      >
        <span class="switch-copy">
          <strong>{{ t('adminLibrary.enableOnDemandDownloads') }}</strong>
          <span>{{ t('adminLibrary.onDemandHint') }}</span>
        </span>
      </q-toggle>
      <q-toggle
        v-if="library === 'shows'"
        v-model="values.enable_prefetch_downloads"
        dense
        left-label
        :disable="busy"
        :aria-label="t('adminLibrary.enablePrefetchDownloads')"
      >
        <span class="switch-copy">
          <strong>{{ t('adminLibrary.enablePrefetchDownloads') }}</strong>
          <span>{{ t('adminLibrary.prefetchHint') }}</span>
        </span>
      </q-toggle>
    </div>
    <q-select
      v-if="video"
      class="q-mt-xs"
      :model-value="values.allowed_languages"
      @update:model-value="values.allowed_languages = $event ?? []"
      :disable="busy"
      :options="languages"
      :label="t('adminLibrary.allowedLanguages')"
      :hint="t('adminLibrary.allowedLanguagesHint')"
      outlined
      dense
      multiple
      use-chips
      emit-value
      map-options
      clearable
    >
      <template #prepend><q-icon name="mdi-translate" size="21px" /></template>
    </q-select>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { libraryColor } from 'src/shared/utils/libraryColors'
import { MEDIA_LANGUAGES } from 'src/shared/utils/mediaLanguages'
import { isLibraryPath } from 'src/features/library/libraryPath'

const props = defineProps({ library: { type: String, required: true }, busy: Boolean })
const values = defineModel({ type: Object, required: true })
const { t } = useI18n()
const video = computed(() => ['movies', 'shows'].includes(props.library))
const languages = computed(() => [
  ...MEDIA_LANGUAGES,
  { value: 'nl', label: 'Nederlands' },
  { value: 'multi', label: t('adminLibrary.multiLanguage') },
])
</script>
