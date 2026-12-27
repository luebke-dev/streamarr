<template>
  <section class="library-empty" :class="{ 'library-empty--scan': afterScan }">
    <div v-if="!afterScan" class="row items-center q-gutter-sm q-mb-sm">
      <q-icon name="mdi-folder-open-outline" size="28px" color="primary" />
      <h2 class="text-h5">
        {{ t(onlyMetadata ? 'setupGuide.noAvailableTitles' : 'setupGuide.emptyCatalog') }}
      </h2>
    </div>
    <p v-if="onlyMetadata" class="text-grey-5">{{ t('setupGuide.discoverTitles') }}</p>
    <p v-else-if="!auth.isSuperuser" class="text-grey-5">{{ t('setupGuide.emptyCatalogUser') }}</p>
    <template v-else>
      <p v-if="settings.availableLibrariesError" role="alert">
        {{ t('setupGuide.loadTypesFailed') }}
      </p>
      <q-linear-progress v-else-if="!settings.availableLibrariesLoaded" indeterminate />
      <template v-else-if="libraries.length">
        <p class="text-grey-5">{{ t('setupGuide.addFiles') }}</p>
        <q-list dark separator>
          <q-item
            v-for="row in libraries"
            :key="row.guid"
            clickable
            :to="'/admin/libraries/' + row.type.toLowerCase()"
            class="q-px-none"
          >
            <q-item-section>
              <q-item-label>{{ t(row.type.toLowerCase()) }}</q-item-label>
              <q-item-label caption class="text-grey-5 library-empty__path">
                {{ row.path || t('adminLibrary.libraryPathRequired') }}
              </q-item-label>
            </q-item-section>
            <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
          </q-item>
        </q-list>
        <p v-if="hasDefaultPath" class="q-mt-md text-grey-5">{{ t('setupGuide.composePath') }}</p>
      </template>
      <p v-else class="text-grey-5">{{ t('setupGuide.enableLibrary') }}</p>
      <div class="row q-gutter-sm q-mt-sm">
        <q-btn
          v-if="libraries.length"
          unelevated
          color="primary"
          no-caps
          icon="mdi-folder-sync-outline"
          :label="t('setupGuide.rescan')"
          :loading="scanning"
          @click="startScan({ replace: afterScan })"
        />
        <q-btn
          :outline="!!libraries.length"
          no-caps
          color="primary"
          icon="mdi-folder-cog-outline"
          :to="mediaType ? '/admin/libraries/' + mediaType.toLowerCase() : '/admin/libraries'"
          :label="t('setupGuide.manageLibraries')"
        />
      </div>
      <p v-if="scanFailed" role="alert" class="q-mt-sm text-negative">
        {{ t('setupGuide.scanFailed') }}
      </p>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { useSettingsStore } from 'src/features/settings/settings'
import { useLibraryScan } from 'src/features/library/useLibraryScan'

const props = defineProps({ mediaType: String, afterScan: Boolean, onlyMetadata: Boolean })
const { t } = useI18n()
const auth = useAuthStore()
const settings = useSettingsStore()
const { scanning, scanFailed, startScan } = useLibraryScan()
const libraries = computed(() =>
  auth.isSuperuser && settings.availableLibrariesLoaded && !settings.availableLibrariesError
    ? settings.availableLibraries.filter(
        (row) => row.enabled && (!props.mediaType || row.type === props.mediaType),
      )
    : [],
)
const hasDefaultPath = computed(() =>
  libraries.value.some((row) => row.path?.startsWith('/library/')),
)
// The admin shell does not fetch the main navigation's library list.
onMounted(() => {
  if (auth.isSuperuser && props.afterScan && !props.onlyMetadata)
    void settings.fetchAvailableLibraries()
})
</script>

<style lang="scss" scoped>
.library-empty:not(.library-empty--scan) {
  max-width: 620px;
  padding: clamp(20px, 4vw, 36px);
  margin: clamp(24px, 9vh, 105px) auto;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.045);
}
.library-empty__path {
  overflow-wrap: anywhere;
}
</style>
