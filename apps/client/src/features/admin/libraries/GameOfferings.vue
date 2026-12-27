<template>
  <div class="settings-panel">
    <div class="panel-header">
      <h2>
        <q-icon class="admin-glyph" name="mdi-controller-classic-outline" size="22px" />
        {{ t('adminLibrary.allowedPlatforms') }}
      </h2>
    </div>
    <q-select
      :model-value="values.allowed_platforms"
      :options="filtered"
      :disable="busy"
      :label="t('adminLibrary.choosePlatforms')"
      :hint="t('adminLibrary.allowedPlatformsHint')"
      stack-label
      :placeholder="values.allowed_platforms.length ? undefined : t('adminLibrary.allPlatforms')"
      class="q-mt-md"
      outlined
      dense
      multiple
      use-input
      input-debounce="0"
      use-chips
      clearable
      emit-value
      map-options
      @filter="filter"
      @update:model-value="values.allowed_platforms = $event ?? []"
    />
  </div>
  <div class="settings-panel">
    <div class="panel-header">
      <h2>
        <q-icon class="admin-glyph" name="mdi-rocket-launch-outline" size="22px" />
        {{ t('adminLibrary.allowedLaunchers') }}
      </h2>
      <q-btn
        flat
        no-caps
        dense
        to="/admin/game-profiles"
        icon-right="mdi-chevron-right"
        :label="t('adminRuntimes.runners')"
      />
    </div>
    <p class="text-body2 text-grey-5 q-mt-sm">{{ t('adminLibrary.launcherHelp') }}</p>
    <q-banner v-if="!hasPc" dense rounded class="bg-grey-10 text-warning">
      {{ t('adminLibrary.launchersPc') }}
    </q-banner>
    <q-skeleton v-if="loading" height="120px" />
    <q-banner v-else-if="error" dense rounded class="bg-grey-10 text-warning" role="alert">
      {{ t('adminLibrary.launchersFailed') }}
      <template #action>
        <q-btn flat no-caps :label="t('common.retry')" @click="refresh" />
      </template>
    </q-banner>
    <div v-else class="stores">
      <label
        v-for="store in data"
        :key="store.launcher"
        class="store"
        :class="{ 'store-disabled': busy || !hasPc }"
      >
        <GameLauncherIcon :launcher="store.launcher" class="text-h5" />
        <span class="col">
          <strong>{{ store.title }}</strong>
          <span class="block text-caption text-grey-5">{{
            store.runner === 'linux' ? 'Linux' : 'Wine'
          }}</span>
        </span>
        <q-toggle
          v-model="values.allowed_launchers"
          :val="store.launcher"
          :aria-label="store.title"
          :disable="busy || !hasPc"
          dense
        />
      </label>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import GameLauncherIcon from 'src/features/gaming/launchers/GameLauncherIcon.vue'
import { launcherPresets } from '../game-runtimes/gameRuntimesService'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'

const props = defineProps({ platforms: { type: Array, required: true }, busy: Boolean })
const values = defineModel({ type: Object, required: true })
const { t } = useI18n()
const { data, loading, error, refresh } = useAsyncResource(launcherPresets, {
  immediate: true,
  initial: [],
})
const hasPc = computed(
  () =>
    !values.value.allowed_platforms.length ||
    props.platforms.some(
      (p) => p.slug === 'pc' && values.value.allowed_platforms.includes(p.value),
    ),
)
const search = ref('')
const filtered = computed(() =>
  props.platforms.filter((p) => (p.label + ' ' + p.slug).toLowerCase().includes(search.value)),
)
function filter(text, update) {
  update(() => {
    search.value = text.trim().toLowerCase()
  })
}
</script>

<style scoped>
.stores {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
  gap: 10px;
  margin-top: 12px;
}
.store {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 14px;
  background: rgb(255 255 255 / 3%);
  border: 1px solid var(--settings-border);
  border-radius: 12px;
  cursor: pointer;
}
.store:focus-within {
  outline: 2px solid var(--q-primary);
}
.store-disabled {
  opacity: 0.6;
  cursor: default;
}
</style>
