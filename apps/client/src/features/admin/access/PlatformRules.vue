<template>
  <div class="platform-rules">
    <q-toggle
      :model-value="selected != null"
      :disable="busy || loading"
      :label="t('access.restrictPlatforms')"
      data-platform-toggle
      @update:model-value="toggle"
    />
    <div v-if="error" role="alert" class="text-warning">
      {{ t('access.platformLoadFailed') }}
      <q-btn dense flat no-caps :label="t('common.retry')" @click="load" />
    </div>
    <q-linear-progress v-else-if="loading" indeterminate />
    <GamePlatformSelect
      v-else-if="selected != null && platforms"
      v-model="selected"
      :busy="busy"
      :platforms="platforms"
      :hint="t('access.platformNote')"
      :empty="t('access.noPlatforms')"
    />
  </div>
</template>
<script setup>
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { getLibraryConfig } from '../libraries/libraryAdminService'
import GamePlatformSelect from '../libraries/GamePlatformSelect.vue'

defineProps({ busy: Boolean })
const selected = defineModel({ type: Array, default: null })
const { t } = useI18n()
const {
  data: platforms,
  loading,
  error,
  refresh,
} = useAsyncResource(async () => {
  const { allowed_platforms: available = [], game_platforms: supported } =
    await getLibraryConfig('games')
  return supported
    .filter(
      (entry) =>
        !available.length ||
        available.includes(entry.value) ||
        selected.value?.includes(entry.slug),
    )
    .map(({ slug, label, value }) => ({
      slug,
      label,
      value: slug,
      disable: !!available.length && !available.includes(value),
    }))
})
async function load() {
  // A failure to load the choices must never replace a saved rule with an empty list.
  if ((await refresh()) && selected.value == null) selected.value = []
}
function toggle(enabled) {
  if (enabled) return load()
  selected.value = null
}
onMounted(() => {
  if (selected.value != null) void refresh()
})
</script>
<style scoped>
.platform-rules {
  display: grid;
  gap: 8px;
  min-width: 0;
}
</style>
