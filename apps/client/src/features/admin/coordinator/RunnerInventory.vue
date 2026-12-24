<template>
  <section class="admin-card inventory">
    <div class="inventory-heading">
      <h2>{{ t('runner.settings') }}</h2>
      <div v-if="gaming && data" class="metrics">
        <span v-for="[key, value] in metrics" :key="key">
          {{ t('runner.' + key) }} <strong>{{ value }}</strong>
        </span>
      </div>
    </div>
    <q-linear-progress v-if="busy" indeterminate />
    <div v-else-if="failed" class="q-pa-md text-warning" role="alert">
      {{ t('runner.unavailable') }}
    </div>
    <template v-else-if="data">
      <p
        v-if="gaming && data.runtime_available === false"
        role="status"
        class="text-warning q-px-md"
      >
        {{ t(data.runtime === 'Docker' ? 'runner.needsDocker' : 'runner.noRuntime') }}
      </p>
      <q-list dark>
        <RunnerDefaults
          v-if="data.settings"
          :settings="data.settings"
          :host="host"
          :runtime="data.runtime"
          :vulkan-encoders="data.vulkan_encoders"
          @saved="applySettings"
          @refresh="load"
          @editing="emit('editing', $event)"
          @saving="emit('saving', $event)"
        />
        <q-item v-if="data.apps.length" clickable @click="showApps = true" class="private-apps">
          <q-item-section avatar><q-icon name="mdi-folder-lock-outline" /></q-item-section>
          <q-item-section>
            <q-item-label>{{ t('runner.private') }}</q-item-label>
            <q-item-label caption>{{ t('runner.bindings', data.apps.length) }}</q-item-label>
          </q-item-section>
          <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
        </q-item>
      </q-list>
      <q-dialog v-model="showApps" @hide="query = ''">
        <q-card dark class="bindings">
          <q-card-section class="row items-center">
            <h2 class="col">{{ t('runner.private') }}</h2>
            <q-btn
              flat
              dense
              round
              icon="mdi-close"
              :aria-label="t('common.close')"
              v-close-popup
            />
          </q-card-section>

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
                  @click="useImage(app.image)"
                >
                  <q-tooltip>{{ t('runner.useImage') }}</q-tooltip>
                </q-btn>
              </q-item-section>
            </q-item>
          </q-list>
          <p v-if="!filtered.length" class="text-grey-5 q-pa-md">{{ t('runner.noMatch') }}</p>
        </q-card>
      </q-dialog>
    </template>
  </section>
</template>
<script setup>
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { getRunnerInventory } from 'src/features/admin/game-runtimes/gameRuntimesService'
import RunnerDefaults from './RunnerDefaults.vue'
const props = defineProps({
  host: { type: String, default: 'default' },
  gaming: { type: Boolean, default: true },
})
const emit = defineEmits(['use-image', 'saved', 'editing', 'saving'])
const showApps = ref(false)
const { t } = useI18n()
const data = ref(null),
  failed = ref(false),
  busy = ref(false),
  query = ref('')
const metrics = computed(() => {
  const s = data.value
  const resources = [
    ['cpu', s.cpu_millis / 1000 || '∞'],
    ['memory', s.memory_mb || '∞'],
  ]
  if (s.settings) return resources
  return [
    ...resources,
    ['sessions', s.max_sessions || '∞'],
    ['user', s.per_user || '∞'],
    ['grace', s.grace_seconds == null ? '–' : s.grace_seconds + ' s'],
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
function useImage(image) {
  showApps.value = false
  emit('use-image', image)
}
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
  if (busy.value) return
  // Reload after a revision conflict discards the dialog and its draft.
  if (data.value) emit('editing', false)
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
usePageRefresh(load, 15000, { enabled: () => failed.value && !busy.value })
</script>
<style scoped lang="scss">
.inventory,
.bindings {
  overflow-wrap: anywhere;
  h2 {
    margin: 0;
    font-size: 18px;
    font-weight: 600;
    line-height: 1.35;
    letter-spacing: -0.01em;
  }
}
.inventory-heading {
  padding: var(--space) var(--space) 15px;
}
.inventory :deep(.q-item) {
  border-top: 1px solid var(--line);
  padding: 14px var(--space);
  .q-item__section--avatar {
    padding-right: 12px;
    min-width: 0;
  }
  .q-icon {
    font-size: 21px;
    color: #bdc3cf;
  }
  .q-item__label {
    line-height: 1.35 !important;
  }
  .q-item__label--caption {
    color: var(--muted);
    margin-top: 3px;
  }
}
.metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  color: var(--muted);
  font-size: 12px;
  margin-top: 6px;
  strong {
    margin-left: 2px;
    font-weight: 550;
    color: #eceff4;
  }
}
.bindings {
  width: 660px;
  max-width: 95vw;
}
</style>
