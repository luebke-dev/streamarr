<template>
  <q-card dark flat bordered class="q-mb-md inventory">
    <q-card-section class="row items-center">
      <q-icon name="mdi-server-network" size="24px" color="primary" class="q-mr-md" />
      <div class="col">
        <div class="text-subtitle1 text-weight-medium">
          {{ data?.settings?.hostname || 'Lightrays' }}
        </div>
        <div class="text-caption text-grey-5" v-if="data && gaming">
          {{ data.runtime }} · {{ data.compositor }} · {{ data.apps.length }}
          {{ t('runner.bindings') }}
        </div>
      </div>
      <q-btn
        round
        flat
        icon="mdi-refresh"
        :aria-label="t('runner.refresh')"
        :loading="busy"
        @click="load"
      />
    </q-card-section>
    <div v-if="failed" class="q-px-md q-pb-md text-amber">{{ t('runner.unavailable') }}</div>
    <template v-if="data">
      <p v-if="gaming && data.runtime_available === false" role="status" class="text-amber q-px-md">
        {{ t(data.runtime === 'Docker' ? 'runner.needsDocker' : 'runner.noRuntime') }}
      </p>
      <div v-if="gaming" class="metrics q-px-md q-pb-md">
        <div v-for="[key, value] in metrics" :key="key">
          <div class="text-caption text-grey-5">{{ t('runner.' + key) }}</div>
          <strong>{{ value }}</strong>
        </div>
      </div>
      <RunnerDefaults
        v-if="data.settings"
        :settings="data.settings"
        :host="host"
        :vulkan-encoders="data.vulkan_encoders"
        @saved="applySettings"
        @refresh="load"
      />
      <q-expansion-item
        v-if="data.apps.length"
        :label="t('runner.private')"
        icon="mdi-folder-lock-outline"
      >
        <div class="text-caption text-grey-5 q-px-md">{{ t('runner.privateHint') }}</div>
        <q-input
          outlined
          dense
          dark
          clearable
          class="q-ma-md"
          v-model="query"
          :label="t('runner.filter')"
        />
        <q-list separator>
          <q-item v-for="app in filtered" :key="app.key">
            <q-item-section>
              <q-item-label class="text-weight-medium">{{ app.group }}</q-item-label>
              <q-item-label caption class="text-grey-5"
                >{{ app.image }} · {{ app.mount_count }} {{ t('runner.mounts') }} ·
                {{ app.read_only }} {{ t('runner.readOnly') }}</q-item-label
              >
              <div v-if="app.games.length">
                <q-btn
                  v-for="game in app.games"
                  :key="game.guid"
                  flat
                  dense
                  no-caps
                  color="primary"
                  :to="'/media/' + game.guid"
                  icon-right="mdi-chevron-right"
                  :label="game.title"
                />
              </div>
              <q-item-label v-else caption
                >{{ t('runner.unmatched') }} · {{ app.key }}</q-item-label
              >
            </q-item-section>
            <q-item-section side>
              <q-btn
                flat
                round
                icon="mdi-file-plus-outline"
                :aria-label="t('runner.useImage')"
                @click="emit('use-image', app.image)"
              >
                <q-tooltip>{{ t('runner.useImage') }}</q-tooltip>
              </q-btn>
            </q-item-section>
          </q-item>
        </q-list>
      </q-expansion-item>
    </template>
  </q-card>
</template>
<script setup>
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { getRunnerInventory } from 'src/services/gameRuntimesService'
import RunnerDefaults from './RunnerDefaults.vue'
const props = defineProps({
  host: { type: String, default: 'default' },
  gaming: { type: Boolean, default: true },
})
const emit = defineEmits(['use-image', 'saved'])
const { t } = useI18n()
const data = ref(null),
  failed = ref(false),
  busy = ref(false),
  query = ref('')
const metrics = computed(() => {
  const s = data.value
  return [
    ['cpu', s.cpu_millis / 1000 || '∞'],
    ['memory', s.memory_mb || '∞'],
    ['sessions', s.max_sessions || '∞'],
    ['user', s.per_user || '∞'],
    ['grace', s.grace_seconds + ' s'],
  ]
})
const filtered = computed(() =>
  data.value.apps.filter((a) =>
    [a.group, a.key, a.image, ...a.games.map((g) => g.title)]
      .join(' ')
      .toLowerCase()
      .includes((query.value || '').trim().toLowerCase()),
  ),
)
function applySettings(settings) {
  if (!data.value) return
  emit('saved', settings)
  Object.assign(data.value, {
    settings,
    max_sessions: settings.max_sessions_global,
    per_user: settings.max_sessions_per_user,
    grace_seconds: settings.reconnect_grace_secs,
    compositor: settings.gow_compositor,
  })
}
async function load() {
  busy.value = true
  try {
    data.value = await getRunnerInventory(props.host)
    failed.value = false
  } catch {
    data.value = null
    failed.value = true
  } finally {
    busy.value = false
  }
}
onMounted(load)
</script>
<style scoped>
.inventory {
  background: #0d1016;
  overflow-wrap: anywhere;
}
.metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
  gap: 10px;
}
.metrics > div {
  padding: 12px;
  background: #ffffff08;
  border-radius: 10px;
}
.metrics strong {
  font-size: 1.15rem;
}
</style>
