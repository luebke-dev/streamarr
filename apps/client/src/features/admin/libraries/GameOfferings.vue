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
    </div>
    <p class="text-body2 text-grey-5 q-mt-sm">{{ t('adminLibrary.launcherHelp') }}</p>
    <q-banner v-if="!hasPc" dense rounded class="bg-grey-10 text-warning">
      {{ t('adminLibrary.launchersPc') }}
    </q-banner>
    <div class="stores">
      <div v-for="store in stores" :key="store.launcher" class="store">
        <label class="store-toggle" :class="{ 'store-disabled': busy || !hasPc || store.disabled }">
          <GameLauncherIcon :launcher="store.launcher" class="text-h5" />
          <span class="store-info">
            <strong>{{ store.title }}</strong>
            <span class="block text-caption text-grey-5"
              >{{ store.runnerName
              }}<template v-if="store.disabled">
                · {{ t('adminRuntimes.inactive') }}</template
              ></span
            >
          </span>
          <q-toggle
            v-model="values.allowed_launchers"
            :val="store.launcher"
            :aria-label="store.title"
            :disable="busy || !hasPc || store.disabled"
            dense
          />
        </label>
        <q-btn
          v-if="store.row"
          class="store-edit"
          flat
          round
          dense
          icon="mdi-cog-outline"
          :aria-label="t('adminRuntimes.editLauncher', { name: store.title })"
          :disable="busy"
          @click="$emit('edit', store.row)"
        >
          <q-tooltip>{{ t('adminRuntimes.editLauncher', { name: store.title }) }}</q-tooltip>
        </q-btn>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import GameLauncherIcon from 'src/features/gaming/launchers/GameLauncherIcon.vue'

const props = defineProps({
  platforms: { type: Array, required: true },
  stores: { type: Array, required: true },
  busy: Boolean,
})
defineEmits(['edit'])
const values = defineModel({ type: Object, required: true })
const { t } = useI18n()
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
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr));
  gap: 10px;
  margin-top: 12px;
}
.store {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 12px;
  background: rgb(255 255 255 / 3%);
  border: 1px solid var(--settings-border);
  border-radius: 12px;
}
.store-toggle {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  padding-block: 12px;
  cursor: pointer;
}
.store-info {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.store:focus-within {
  outline: 2px solid var(--q-primary);
}
.store-disabled {
  opacity: 0.6;
  cursor: default;
}
</style>
