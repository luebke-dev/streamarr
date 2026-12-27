<template>
  <div class="runner-settings">
    <div class="text-subtitle1 text-weight-medium">{{ t('runner.limits') }}</div>
    <p class="text-caption text-grey-5">{{ t('runner.inherit') }}</p>
    <div class="row q-col-gutter-md">
      <div v-for="[key, label, min, max, scale] in limits" :key="key" class="col-12 col-sm-6">
        <q-input
          outlined
          dense
          dark
          clearable
          type="number"
          step="any"
          :min="min / scale"
          :max="max / scale"
          :label="t('runner.' + label)"
          :model-value="value(key, scale)"
          :placeholder="hint(key, scale)"
          :hint="t('runner.default') + ' · ' + hint(key, scale)"
          @update:model-value="update(key, $event, scale)"
        />
      </div>
    </div>
    <p v-if="!validLimits(modelValue)" class="text-negative">{{ t('runner.invalid') }}</p>
    <template v-if="extras.length">
      <div class="text-subtitle1 text-weight-medium q-mt-md">{{ t('runner.compatibility') }}</div>
      <p v-if="extras.includes('STREAMARR_GE_PROTON')" class="text-caption text-grey-5">
        {{ t(kind === 'steam' ? 'runner.steamProton' : 'runner.gameProton') }}
      </p>
      <p v-if="extras.includes('WINEPREFIX')" class="text-caption text-grey-5">
        {{ t('runner.support') }}
      </p>
      <div class="row q-col-gutter-md">
        <div v-for="key in extras" :key="key" class="col-12 col-sm-6">
          <q-select
            v-if="flags.includes(key)"
            clearable
            outlined
            dense
            dark
            emit-value
            map-options
            :model-value="modelValue[key]"
            :options="choices"
            :label="t('runner.' + key)"
            :hint="t('runner.default') + ' · ' + hint(key)"
            @update:model-value="update(key, $event)"
          />
          <q-input
            v-else
            clearable
            outlined
            dense
            dark
            :label="t('runner.' + key)"
            :model-value="modelValue[key]"
            :placeholder="hint(key)"
            :hint="key"
            @update:model-value="update(key, $event)"
          />
        </div>
      </div>
    </template>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { runnerFields, setOption, limits, validLimits } from './runnerSettings'
const { t } = useI18n()
const props = defineProps({
  modelValue: { type: Object, required: true },
  inherited: { type: Object, default: () => ({}) },
  kind: String,
  profile: String,
})
const emit = defineEmits(['update:modelValue'])
const flags = [
  'STREAMARR_GE_PROTON',
  'WINEESYNC',
  'WINEFSYNC',
  'STREAMARR_SKIP_DXVK',
  'STREAMARR_SKIP_VKD3D',
  'RETRO_N64_VULKAN',
]
const choices = computed(() =>
  ['1', '0'].map((v) => ({ label: t(v === '1' ? 'runner.on' : 'runner.off'), value: v })),
)
const extras = computed(() =>
  [...runnerFields(props.kind, props.profile, { ...props.inherited, ...props.modelValue })].filter(
    (k) => !limits.some(([key]) => key === k),
  ),
)
function value(key, scale) {
  return key in props.modelValue ? Number(props.modelValue[key]) / scale : null
}
function hint(key, scale) {
  const v = props.inherited[key]
  if (v == null) return t('runner.auto')
  if (flags.includes(key)) return choices.value.find((c) => c.value === v)?.label || v
  return scale ? String(Number(v) / scale) : String(v)
}
function update(key, v, scale) {
  emit('update:modelValue', setOption(props.modelValue, key, v, scale))
}
</script>
