<template>
  <q-card v-if="isSupported" flat bordered class="q-mb-md device-scale">
    <q-toggle
      left-label
      class="full-width justify-between no-wrap q-pa-md"
      :model-value="active"
      @update:model-value="setActive"
    >
      <span class="text-subtitle1 text-weight-medium">{{ t('couch.scale') }}</span>
      <span class="block text-body2 text-grey-5">{{ t('couch.scope') }}</span>
    </q-toggle>
  </q-card>
  <q-linear-progress v-if="palette.status === 'loading'" indeterminate />
  <q-banner v-else-if="palette.status === 'error'" rounded class="bg-grey-10" role="alert">
    {{ t('settings.colors.loadError') }}
    <template #action>
      <q-btn flat no-caps :label="t('common.refresh')" @click="palette.load" />
    </template>
  </q-banner>
  <q-card v-else-if="palette.status === 'ready'" flat bordered class="appearance">
    <q-card-section>
      <h2 class="text-h6 q-mt-none q-mb-md" id="schemes">{{ t('settings.colors.scheme') }}</h2>
      <div class="schemes" role="group" aria-labelledby="schemes">
        <q-btn
          v-for="(colors, name) in presets"
          :key="name"
          flat
          no-caps
          class="scheme"
          :aria-pressed="matches(colors)"
          :disable="palette.saving"
          @click="setGroup(themeRoles, colors)"
        >
          <span class="swatches" aria-hidden="true">
            <span
              v-for="role in themeRoles"
              :key="role"
              :style="{ backgroundColor: colors[role] ?? palette.defaults[role] }"
            />
          </span>
          <span>{{ t('settings.colors.' + name) }}</span>
          <q-icon v-if="matches(colors)" class="selected" name="mdi-check" size="18px" />
        </q-btn>
      </div>
    </q-card-section>
    <template v-for="group in groups" :key="group.name">
      <q-separator />
      <q-card-section :class="group.name">
        <div class="row items-center justify-between q-mb-md">
          <h2 class="text-h6 q-my-none">{{ t('settings.colors.' + group.name) }}</h2>
          <q-btn
            v-if="group.name === 'libraries'"
            flat
            dense
            no-caps
            icon="mdi-restore"
            :label="t('common.reset')"
            :disable="palette.saving || !libraries.some((key) => key in palette.current)"
            @click="setGroup(libraries)"
          />
        </div>
        <div class="custom-colors">
          <ColorField
            v-for="role in group.roles"
            :key="role"
            opaque
            hide-bottom-space
            :label="t(group.prefix + role)"
            :model-value="palette.values[role]"
            :disable="palette.saving"
            :error="!isOpaqueHex(palette.values[role])"
            :error-message="t('settings.colors.invalid')"
            @update:model-value="(value) => change(role, value)"
          />
        </div>
      </q-card-section>
    </template>
    <q-card-actions align="right">
      <q-btn
        flat
        no-caps
        :disable="!palette.dirty || palette.saving"
        :label="t('common.cancel')"
        @click="palette.discard"
      />
      <q-btn
        unelevated
        no-caps
        color="primary"
        :label="t('common.save')"
        :loading="palette.saving"
        :disable="!palette.dirty || !palette.valid"
        @click="save"
      />
    </q-card-actions>
  </q-card>
</template>

<script setup>
import { onBeforeUnmount } from 'vue'
import { Notify } from 'quasar'
import { useI18n } from 'vue-i18n'
import ColorField from 'src/shared/components/ColorField.vue'
import { useAppearanceStore } from 'src/features/account/appearance/appearance'
import { themeRoles, isOpaqueHex } from 'src/shared/utils/brandingTheme'
import { libraries } from 'src/shared/utils/libraryColors'
import { useCouchMode } from 'src/shared/navigation/useCouchMode'

const { t } = useI18n()
const { active, isSupported, setActive } = useCouchMode()
const palette = useAppearanceStore()
const groups = [
  { name: 'custom', prefix: 'settings.colors.', roles: themeRoles },
  { name: 'libraries', prefix: 'statistics.media.', roles: libraries },
]
const presets = {
  server: {},
  lagoon: { primary: '#29D3BB', secondary: '#49ACFF', accent: '#CFEC73' },
  orchid: { primary: '#B399FF', secondary: '#F18AD0', accent: '#64D5FF' },
  sunset: { primary: '#FF9763', secondary: '#FF626E', accent: '#FFD36B' },
}

function setGroup(roles, colors = {}) {
  const next = { ...palette.current }
  for (const role of roles) delete next[role]
  palette.edit({ ...next, ...colors })
}

function matches(colors) {
  return themeRoles.every((role) => palette.current[role] === colors[role])
}

function change(role, value) {
  const next = { ...palette.current, [role]: value?.trim().toUpperCase() ?? '' }
  if (next[role] === palette.defaults[role]) delete next[role]
  palette.edit(next)
}

async function save() {
  const result = await palette.save()
  if (result === undefined) return
  Notify.create({
    type: result ? 'positive' : 'negative',
    message: t(result ? 'common.saved' : 'settings.colors.saveError'),
  })
}

onBeforeUnmount(palette.discard)
</script>

<style lang="scss" scoped>
.appearance {
  container-type: inline-size;
}
.schemes,
.custom-colors {
  display: grid;
  gap: 16px;
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.schemes {
  gap: 10px;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
@container (max-width: 621px) {
  .schemes {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .custom-colors {
    grid-template-columns: minmax(0, 1fr);
  }
}
.scheme {
  min-width: 0;
  padding: 18px 4px 12px;
  border: 1px solid #ffffff24;
  background: #ffffff04;
  :deep(.q-btn__content) {
    flex-direction: column;
    gap: 10px;
  }
  &[aria-pressed='true'] {
    border-color: var(--accent);
    background: color-mix(in srgb, var(--accent) 10%, transparent);
  }
  .selected {
    position: absolute;
    right: 7px;
    top: 7px;
    color: var(--accent);
  }
}
.swatches {
  display: flex;
  isolation: isolate;
  span {
    width: 28px;
    height: 28px;
    border-radius: 50%;
    box-shadow:
      0 0 0 2px #101113,
      inset 0 0 0 1px #ffffff30;
    & + span {
      margin-left: -6px;
    }
  }
}
</style>
