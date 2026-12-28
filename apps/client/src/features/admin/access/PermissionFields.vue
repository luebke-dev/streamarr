<template>
  <div class="permission-fields">
    <div class="library-selection">
      <q-toggle
        v-if="individual"
        :model-value="values.allowed_libraries != null"
        :label="t('editUser.chooseLibraries')"
        :disable="busy"
        @update:model-value="(enabled) => (values.allowed_libraries = enabled ? [] : null)"
      />
      <q-select
        v-if="!individual || values.allowed_libraries != null"
        v-model="values.allowed_libraries"
        :options="libraries"
        :label="t('adminGroups.allowedLibraries')"
        multiple
        use-chips
        emit-value
        map-options
        outlined
        dense
        :disable="busy"
      />
      <p v-if="values.allowed_libraries?.length === 0" class="note text-warning">
        {{ t('editUser.noLibraries') }}
      </p>
    </div>
    <div>
      <h3>{{ t('adminGroups.streamingLimits') }}</h3>
      <div class="limits">
        <q-input
          v-for="[key, label] in STREAM_LIMITS"
          :key="key"
          :model-value="values[key]"
          :label="t('adminGroups.' + label)"
          :name="key"
          outlined
          dense
          type="number"
          min="0"
          step="1"
          :clearable="individual"
          :disable="busy"
          hide-bottom-space
          :rules="[validLimit]"
          @update:model-value="(v) => (values[key] = v === null || v === '' ? null : Number(v))"
        />
      </div>
    </div>
    <div>
      <q-toggle
        v-if="scope === 'server'"
        v-model="values.mcp_enabled"
        :disable="busy"
        :label="t('mcp.enable')"
      />
      <q-toggle
        v-else
        :model-value="values.mcp_enabled === false"
        :disable="busy"
        :label="t('mcp.block')"
        @update:model-value="
          (blocked) => (values.mcp_enabled = blocked ? false : individual ? null : true)
        "
      />
      <p class="note">{{ t(scope === 'server' ? 'mcp.serverHint' : 'mcp.denyHint') }}</p>
    </div>
    <div>
      <h3>{{ t('adminGroups.qualityLimits') }}</h3>
      <div class="qualities">
        <q-select
          v-model="values.max_video_quality"
          :options="VIDEO_QUALITY_OPTIONS"
          :label="t('adminGroups.maxVideoQuality')"
          outlined
          dense
          emit-value
          map-options
          :clearable="individual"
          :disable="busy"
        />
        <q-select
          v-model="values.max_audio_quality"
          :options="audioQualityOptions"
          :label="t('adminGroups.maxAudioQuality')"
          outlined
          dense
          emit-value
          map-options
          :clearable="individual"
          :disable="busy"
        />
      </div>
    </div>
    <LibraryAccessFields
      v-if="!administrator"
      v-model="values"
      :individual="individual"
      :server="scope === 'server'"
      :restricted-launchers="restrictedLaunchers"
      :server-limits="serverLimits"
      :server-age="serverAge"
      :busy="busy"
    />
    <q-select
      v-if="individual"
      v-model="values.favorites_permanent"
      :options="favoriteOptions"
      :label="t('adminGroups.favoritesPermanent')"
      outlined
      dense
      emit-value
      map-options
      :display-value="
        favoriteOptions.find((o) => o.value === (values.favorites_permanent ?? null)).label
      "
      stack-label
      :disable="busy"
    />
    <q-toggle
      v-else
      v-model="values.favorites_permanent"
      :label="t('adminGroups.favoritesPermanent')"
      :disable="busy"
    />
    <q-expansion-item
      class="quotas"
      :label="t('editUser.quotas')"
      icon="mdi-timer-outline"
      :caption="
        rateCount
          ? t('editUser.quotasSet', { count: rateCount })
          : t(individual ? 'editUser.inherited' : 'adminGroups.unlimitedHint')
      "
    >
      <div class="rate-fields">
        <LimitPeriodPair
          v-for="[name, label] in RATE_LIMITS"
          :key="name"
          v-model:limit="values[name + '_limit']"
          v-model:period="values[name + '_period_minutes']"
          :limit-label="t('adminGroups.' + label)"
          :period-label="t('adminGroups.period')"
          :period-options="periodOptions"
          :individual="individual"
          :busy="busy"
        />
      </div>
    </q-expansion-item>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import LimitPeriodPair from './LimitPeriodPair.vue'
import LibraryAccessFields from './LibraryAccessFields.vue'
import {
  RATE_LIMITS,
  STREAM_LIMITS,
  VIDEO_QUALITY_OPTIONS,
  buildAudioQualityOptions,
  buildLibraryOptions,
  buildPeriodOptions,
} from 'src/features/admin/access/userEditOptions'

const props = defineProps({
  scope: {
    type: String,
    required: true,
    validator: (value) => ['user', 'group', 'server'].includes(value),
  },
  busy: Boolean,
  administrator: Boolean,
  restrictedLaunchers: Boolean,
  serverAge: Number,
  serverLimits: { type: Array, default: () => [] },
})
const values = defineModel({ type: Object, required: true })
const { t } = useI18n()
const individual = computed(() => props.scope === 'user')
const libraries = computed(() => buildLibraryOptions(t))
const audioQualityOptions = computed(() => buildAudioQualityOptions(t))
const periodOptions = computed(() => buildPeriodOptions(t))
const favoriteOptions = computed(() => [
  { label: t('editUser.inherited'), value: null },
  { label: t('common.enabled'), value: true },
  { label: t('common.disabled'), value: false },
])
const rateCount = computed(
  () => RATE_LIMITS.filter(([name]) => values.value[name + '_limit'] != null).length,
)
function validLimit(value) {
  return (
    (individual.value && (value == null || value === '')) ||
    (Number.isInteger(Number(value)) && Number(value) >= 0 && value !== '' && value != null) ||
    t('adminSettings.permissions.invalidLimit')
  )
}
</script>
<style scoped lang="scss">
.permission-fields {
  container: permissions / inline-size;
  display: grid;
  gap: 20px;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
  h3 {
    margin: 0 0 11px;
    font-size: 15px;
    line-height: 1.4;
    font-weight: 560;
    color: #e3e7ed;
  }
  .note {
    margin: 6px 0 0;
    font-size: 12px;
  }
  .library-selection .q-toggle {
    margin-bottom: 6px;
  }
  .limits,
  .qualities {
    display: grid;
    gap: 12px;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  }
  .quotas {
    border: 1px solid #ffffff1a;
    border-radius: 12px;
    overflow: hidden;
  }
  .rate-fields {
    padding: 10px 12px 14px;
    display: grid;
    gap: 14px;
  }
  :deep(.q-item__section--avatar) {
    min-width: 34px;
    padding-right: 10px;
  }
  :deep(.q-field__control) {
    border-radius: 9px;
  }
  :deep(.q-toggle__label) {
    overflow-wrap: anywhere;
  }
}
</style>
