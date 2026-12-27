<template>
  <q-list separator class="permission-list">
    <q-item v-for="grant in scopes" :key="grant" tag="label" class="q-px-none q-py-sm">
      <q-item-section>
        <q-item-label>{{ title(grant) }}</q-item-label>
        <q-item-label caption class="text-grey-5">{{ description(grant) }}</q-item-label>
      </q-item-section>
      <q-item-section side>
        <q-icon v-if="required.includes(grant)" name="mdi-check" size="21px" class="q-mr-sm">
          <q-tooltip>{{ t('integrations.required') }}</q-tooltip>
        </q-icon>
        <q-checkbox
          v-else
          :model-value="selected.includes(grant)"
          :disable="disabled"
          :aria-label="description(grant)"
          @update:model-value="toggle(grant, $event)"
        />
      </q-item-section>
    </q-item>
  </q-list>
</template>

<script setup>
import { useI18n } from 'vue-i18n'

const selected = defineModel({ type: Array, required: true })
const props = defineProps({
  scopes: { type: Array, required: true },
  required: { type: Array, default: () => [] },
  personalApi: Boolean,
  disabled: Boolean,
})
const { t } = useI18n()
const title = (scope) => (scope === 'catalog' ? t('mcp.catalog') : t('mcp.labels.' + scope))
const description = (scope) =>
  scope === 'catalog' ? t('integrations.catalog') : t('mcp.permissions.' + scope)

// Keep dependent choices visible. The server independently checks the exact set.
function toggle(scope, enabled) {
  const values = new Set(selected.value)
  if (enabled) values.add(scope)
  else values.delete(scope)
  if (props.personalApi) {
    if (!enabled && scope === 'activity') {
      values.delete('control')
      values.delete('game_status')
    }
    if (!enabled && !values.has('game_status')) {
      values.delete('game_start')
      values.delete('game_end')
    }
    if (values.has('game_start') || values.has('game_end')) values.add('game_status')
    if (values.has('control') || values.has('game_status')) values.add('activity')
  }
  selected.value = props.scopes.filter(
    (grant) => props.required.includes(grant) || values.has(grant),
  )
}
</script>

<style scoped>
.permission-list :deep(.q-item__section--side) {
  padding-left: 8px;
}
</style>
