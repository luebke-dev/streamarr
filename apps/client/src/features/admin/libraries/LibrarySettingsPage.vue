<template>
  <q-page v-if="loading || error || !data" class="admin-config">
    <q-banner v-if="error" rounded class="bg-grey-10 text-warning" role="alert">
      {{ t('adminLibrary.settingsLoadError') }}
      <template #action>
        <q-btn flat no-caps :label="t('common.retry')" @click="refresh" />
      </template>
    </q-banner>
    <template v-else>
      <q-skeleton height="48px" class="q-mb-md" />
      <q-skeleton height="180px" />
    </template>
  </q-page>
  <SettingsSections
    v-else
    :key="libraryId"
    :sections="sections"
    :label="t('adminLibrary.libraryConfiguration')"
    class="library-settings"
    v-slot="{ active, opened, current }"
  >
    <section :aria-label="current.label" :data-section="active">
      <template v-for="area in ['general', 'naming', 'optimization', 'cleanup']" :key="area">
        <SettingsForm
          v-if="opened.has(area)"
          v-show="active === area"
          track-changes
          :label="t('common.save')"
          :load="() => project(area, data.config)"
          :save="(values, saved) => save(area, values, saved)"
          @dirty="mark(dirty, area, $event)"
          @saving="mark(saving, area, $event)"
          v-slot="{ values, saving: busy }"
        >
          <LibraryGeneral
            v-if="area === 'general'"
            :library="data.type"
            :model-value="values"
            :busy="busy"
          />
          <LibraryNaming
            v-else-if="area === 'naming'"
            v-model="values.naming"
            :schema="data.config.naming.schema"
            :library="data.type"
            :busy="busy"
          />
          <FavoriteOptimizationSettings
            v-else-if="area === 'optimization'"
            v-model="values.favorite_optimization"
            :busy="busy"
          />
          <FavoriteCleanupSettings v-else v-model="values.favorite_cleanup" :busy="busy" />
        </SettingsForm>
      </template>
      <GameLibraryRuntimes
        v-if="opened.has('offerings') || opened.has('runners')"
        :section="active"
        :platforms="data.config.game_platforms"
        :load-offerings="
          opened.has('offerings') ? () => project('offerings', data.config) : undefined
        "
        :save-offerings="(values, saved) => save('offerings', values, saved)"
        @dirty="mark(dirty, 'offerings', $event)"
        @saving="mark(saving, 'offerings', $event)"
      />
      <LibraryOverlays
        v-if="opened.has('overlays')"
        v-show="active === 'overlays'"
        :library="data.type"
      />
      <QualityProfiles
        v-if="opened.has('quality')"
        v-show="active === 'quality'"
        :library="data.type"
        @dirty="mark(dirty, 'quality', $event)"
        @saving="mark(saving, 'quality', $event)"
      />
      <ScoringConfigPanel
        v-if="opened.has('scoring')"
        v-show="active === 'scoring'"
        :media-type="data.type"
        @dirty="mark(dirty, 'scoring', $event)"
        @saving="mark(saving, 'scoring', $event)"
      />
      <GameLibraryAudit v-if="opened.has('audit')" v-show="active === 'audit'" />
    </section>
  </SettingsSections>
</template>

<script setup>
import { computed, reactive, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { libraryForType } from 'src/shared/composables/useMediaFormatters'
import SettingsSections from '../configuration/SettingsSections.vue'
import SettingsForm from '../configuration/SettingsForm.vue'
import LibraryOverlays from '../overlays/LibraryOverlays.vue'
import { getLibrary, getLibraryConfig, saveLibraryConfig } from './libraryAdminService'
import LibraryGeneral from './LibraryGeneral.vue'
import GameLibraryRuntimes from '../game-runtimes/GameLibraryRuntimes.vue'
import LibraryNaming from './LibraryNaming.vue'
import FavoriteOptimizationSettings from './FavoriteOptimizationSettings.vue'
import FavoriteCleanupSettings from './FavoriteCleanupSettings.vue'
import GameLibraryAudit from './GameLibraryAudit.vue'
import ScoringConfigPanel from './ScoringConfigPanel.vue'
import QualityProfiles from './QualityProfiles.vue'

const props = defineProps({ libraryId: { type: String, required: true } })
const { t } = useI18n()
const $q = useQuasar()
const dirty = reactive(new Set())
const saving = reactive(new Set())
function mark(group, area, enabled) {
  if (enabled) group.add(area)
  else group.delete(area)
}

async function load() {
  const id = props.libraryId.toLowerCase()
  const library = libraryForType(id) || libraryForType((await getLibrary(id)).type)
  if (!library) throw new Error('Unknown library type')
  const type = library.toLowerCase()
  return { type, config: await getLibraryConfig(type) }
}
const { data, loading, error, refresh } = useAsyncResource(load, {
  immediate: true,
  watch: () => props.libraryId,
})
watch(
  () => props.libraryId,
  () => {
    dirty.clear()
    saving.clear()
  },
)

const sections = computed(() => {
  const { type, config } = data.value
  return [
    ['general', 'mdi-tune'],
    ['offerings', 'mdi-gamepad-variant-outline', type === 'games'],
    ['runners', 'mdi-cube-outline', type === 'games'],
    ['overlays', 'mdi-image-multiple-outline'],
    ['quality', 'mdi-sort-variant'],
    ['scoring', 'mdi-scale-balance', ['movies', 'shows'].includes(type)],
    ['naming', 'mdi-rename-box-outline', !!config.naming?.schema],
    ['audit', 'mdi-folder-search-outline', type === 'games'],
    [
      'optimization',
      'mdi-content-save-cog-outline',
      ['movies', 'shows'].includes(type) && !!config.favorite_optimization,
    ],
    ['cleanup', 'mdi-delete-clock-outline', !!config.favorite_cleanup],
  ]
    .filter(([, , available]) => available !== false)
    .map(([value, icon]) => ({
      value,
      icon,
      label: t('adminLibrary.sections.' + value),
      dirty: dirty.has(value),
    }))
})

// The API returns the entire library. A new baseline belongs only to the saved
// section. In particular a path or naming edit must never send a cleanup policy.
function project(
  area,
  {
    naming,
    favorite_cleanup,
    favorite_optimization,
    allowed_platforms,
    allowed_launchers,
    ...general
  },
) {
  delete general.game_platforms
  if (area === 'offerings')
    return {
      allowed_platforms: [...(allowed_platforms || [])],
      allowed_launchers: [...(allowed_launchers || [])],
    }
  if (area === 'naming') return { naming: { ...naming.current } }
  if (area === 'optimization') return { favorite_optimization: { ...favorite_optimization } }
  if (area === 'cleanup') return { favorite_cleanup: { ...favorite_cleanup } }
  return general
}
async function save(area, values, saved) {
  const patch = Object.fromEntries(
    Object.entries(values).filter(
      ([key, value]) => JSON.stringify(value) !== JSON.stringify(saved[key]),
    ),
  )
  return project(area, await saveLibraryConfig(data.value.type, patch))
}

function confirmLeave(to) {
  if (to.meta.requiresAuth === false) return true
  if (saving.size) return false
  if (!dirty.size) return true
  return new Promise((resolve) => {
    $q.dialog({
      dark: true,
      title: t('common.unsavedChanges'),
      message: t('adminLibrary.discardChanges', {
        sections: sections.value
          .filter((s) => s.dirty)
          .map((s) => s.label)
          .join(', '),
      }),
      cancel: { label: t('common.cancel'), flat: true, noCaps: true },
      ok: { label: t('common.discard'), color: 'negative', noCaps: true },
    })
      .onOk(() => resolve(true))
      .onDismiss(() => resolve(false))
  })
}
onBeforeRouteLeave(confirmLeave)
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || confirmLeave(to))
</script>

<style lang="scss">
.library-settings {
  padding-block: clamp(12px, 2vw, 22px) 28px;
  --settings-muted: #b0b3bc;
  > section {
    margin-top: 20px;
    min-width: 0;
  }
  .settings-form {
    gap: 14px;
  }
  .settings-panel {
    margin-top: 0;
    background: var(--admin-panel);
    border-color: var(--admin-line);
    padding: clamp(16px, 2.8cqi, 24px);
  }
  .settings-panel h2,
  .admin-card .text-h6 {
    font-size: 17px;
    line-height: 1.4;
    font-weight: 600;
    letter-spacing: -0.01em;
  }
  .panel-header {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 12px;
  }
  .panel-header h2 {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .switch-list .q-toggle {
    flex-wrap: nowrap;
  }
  .switch-list .q-toggle__label {
    min-width: 0;
    flex: 1;
  }
  .q-field__bottom {
    position: static;
  }
  .q-field__messages {
    line-height: 1.4;
  }
  .q-field--with-bottom {
    padding-bottom: 0;
  }
  .q-field .q-field__messages {
    overflow-wrap: anywhere;
  }
  .q-toggle,
  .q-input,
  .q-select {
    scroll-margin-block: 74px;
  }
  .rule-list {
    overflow: hidden;
  }
  .rule-list .q-expansion-item__container > .q-item {
    min-height: 66px;
    padding: 12px clamp(14px, 2.8cqi, 24px);
  }
  .rule-list .q-item__section--avatar {
    min-width: 38px;
    color: #b7c8dd;
    padding-right: 12px;
  }
  .rule-list .q-item__label {
    font-weight: 500;
  }
  .rule-list .q-item__label--caption {
    font-weight: 400;
    color: var(--settings-muted);
    line-height: 1.4 !important;
  }
  .form-actions {
    align-items: center;
    gap: 8px;
  }
  .form-actions.has-changes {
    position: sticky;
    bottom: 0;
    z-index: 2;
    background: var(--admin-bg);
    padding-block: 10px max(10px, env(safe-area-inset-bottom, 0px));
    border-top: 1px solid var(--settings-border);
  }
  .form-actions .restore {
    margin-right: auto;
    font-weight: 500;
    color: #c1c6ce;
  }
  @container system-settings (max-width: 760px) {
    .settings-tabs {
      display: none;
    }
    .section-select {
      display: flex;
    }
    > section {
      margin-top: 14px;
    }
    .form-actions .restore {
      flex-basis: 100%;
    }
  }
}
</style>
