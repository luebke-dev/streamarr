<template>
  <div class="settings-panel">
    <div class="panel-header">
      <h2>
        <q-icon class="admin-glyph" name="mdi-cube-outline" size="22px" />
        {{ t('adminRuntimes.runners') }}
      </h2>
      <q-btn
        dense
        round
        flat
        icon="mdi-plus"
        :aria-label="t('adminRuntimes.createRuntime')"
        @click="$emit('create')"
      >
        <q-tooltip>{{ t('adminRuntimes.createRuntime') }}</q-tooltip>
      </q-btn>
    </div>
    <p class="text-body2 text-grey-5 q-mt-sm">{{ t('adminRuntimes.runnerHelp') }}</p>
    <section v-for="group in groups" :key="group.key">
      <h3 class="text-subtitle2 text-grey-5 q-mt-lg q-mb-sm">
        {{ t('adminRuntimes.' + group.key) }}
      </h3>
      <div class="profile-list">
        <article v-for="row in group.rows" :key="row.guid" class="admin-card profile">
          <div class="runner-header">
            <q-icon aria-hidden="true" color="primary" :name="runnerIcon(row.kind)" size="25px" />
            <strong class="runner-name">{{ title(row) }}</strong>
            <q-toggle
              dense
              class="runner-switch"
              :disable="busy"
              :model-value="row.enabled !== false"
              :aria-label="t('adminRuntimes.enable', { name: title(row) })"
              @update:model-value="$emit('enable', row, $event)"
            />
          </div>
          <div class="text-caption text-grey-5">
            {{ t('adminRuntimes.scope.' + row.state_scope) }}
            <template v-if="row.manifest?.local_build">
              · {{ t('adminRuntimes.localBuild') }}</template
            >
          </div>
          <code class="runtime-image" :title="row.docker_image">{{
            compactImage(row.docker_image)
          }}</code>
          <div v-if="row.manifest?.platforms?.length" class="platform-info">
            <details v-if="row.manifest.platforms.length > 3">
              <summary>
                {{ t('adminRuntimes.platformCount', { count: row.manifest.platforms.length }) }}
              </summary>
              <div class="chips">
                <span
                  v-for="slug in row.manifest.platforms"
                  :key="slug"
                  :title="row.manifest.cores?.[slug]"
                  >{{ names.get(slug) || slug }}</span
                >
              </div>
            </details>
            <div v-else class="chips">
              <span v-for="slug in row.manifest.platforms" :key="slug">{{
                names.get(slug) || slug
              }}</span>
            </div>
          </div>
          <div class="runner-actions">
            <RunnerFirmware
              v-if="row.kind === 'libretro' && row.is_builtin"
              class="firmware-status"
            />
            <span v-else-if="row.kind === 'emulator'" class="text-caption text-grey-5 col">{{
              t('adminRuntimes.unknownBios')
            }}</span>
            <q-space v-else />
            <q-btn
              flat
              dense
              round
              icon="mdi-pencil"
              :aria-label="t('common.edit')"
              @click="$emit('edit', row)"
            />
            <q-btn
              flat
              dense
              round
              icon="mdi-dots-vertical"
              :aria-label="t('adminRuntimes.actions')"
            >
              <q-menu auto-close>
                <q-list>
                  <q-item clickable @click="$emit('clone', row)">
                    <q-item-section avatar><q-icon name="mdi-content-copy" /></q-item-section>
                    <q-item-section>{{ t('runner.clone') }}</q-item-section>
                  </q-item>
                  <q-item
                    v-if="!row.is_builtin"
                    clickable
                    :disable="inUse(row)"
                    @click="$emit('delete', row)"
                  >
                    <q-item-section avatar><q-icon name="mdi-delete-outline" /></q-item-section>
                    <q-item-section>{{ t('common.delete') }}</q-item-section>
                  </q-item>
                </q-list>
              </q-menu>
            </q-btn>
          </div>
        </article>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import RunnerFirmware from './RunnerFirmware.vue'

const props = defineProps({
  runners: { type: Array, required: true },
  platforms: { type: Array, required: true },
  inUse: { type: Function, required: true },
  busy: Boolean,
})
defineEmits(['create', 'edit', 'clone', 'delete', 'enable'])
const { t } = useI18n()
const names = computed(() => new Map(props.platforms.map((p) => [p.slug, p.label])))
const groups = computed(() =>
  [
    {
      key: 'included',
      rows: props.runners
        .filter((r) => r.is_builtin)
        .sort((a, b) => Number(!!a.manifest?.local_build) - Number(!!b.manifest?.local_build)),
    },
    { key: 'personal', rows: props.runners.filter((r) => !r.is_builtin) },
  ].filter((group) => group.rows.length),
)
function title(row) {
  return row.is_builtin && row.manifest?.title ? row.manifest.title : row.name
}
function compactImage(image) {
  return image.replace(/@sha256:([a-f0-9]{12})[a-f0-9]{52}$/i, ' · $1')
}
function runnerIcon(kind) {
  return (
    {
      linux: 'mdi-linux',
      wine: 'mdi-microsoft-windows',
      libretro: 'mdi-controller-classic-outline',
      emulator: 'mdi-gamepad-variant-outline',
    }[kind] || 'mdi-cube-outline'
  )
}
</script>

<style scoped>
section + section {
  margin-top: 24px;
}
.profile-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 20rem), 1fr));
  gap: 12px;
}
.profile {
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: rgb(255 255 255 / 3%);
  border: 1px solid var(--settings-border);
  padding: 16px;
  border-radius: 14px;
}
.runner-header,
.runner-actions,
.chips {
  display: flex;
  align-items: center;
  gap: 8px;
}
.runner-header {
  margin-bottom: 6px;
}
.runner-name {
  font-size: 1rem;
  flex: 1;
  overflow-wrap: anywhere;
}
.runtime-image {
  font-size: 0.78rem;
  color: #b0bec5;
  margin-top: 6px;
  line-height: 1.4;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.runner-actions {
  margin-top: auto;
  padding-top: 10px;
  gap: 4px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.platform-info {
  margin-top: 12px;
}
summary {
  cursor: pointer;
  font-size: 0.88rem;
  margin-bottom: 4px;
}
.chips {
  flex-wrap: wrap;
  gap: 4px;
}
.chips span {
  border-radius: 6px;
  padding: 2px 7px;
  background: rgb(255 255 255 / 8%);
  font-size: 0.79rem;
  overflow-wrap: anywhere;
}
</style>
