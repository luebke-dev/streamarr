<template>
  <q-select
    v-if="multipleRows || automatic"
    v-model="mode"
    :label="$t('pageLayouts.listSource')"
    :options="sources"
    emit-value
    map-options
    outlined
    dense
  />
  <q-select
    v-if="mode === 'list'"
    v-model="listGuid"
    :label="$t('pageLayouts.list')"
    :options="listOptions"
    emit-value
    map-options
    outlined
    dense
  />
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  multipleRows: Boolean,
  listOptions: { type: Array, required: true },
})
const listGuid = defineModel('listGuid')
const updateSource = defineModel('updateSource')
const prefix = defineModel('prefix')
const { t } = useI18n()
const forYou = 'rec:for_you:'
const because = 'rec:because:'
const automatic = computed(() =>
  Boolean(updateSource.value || (prefix.value && ![forYou, because].includes(prefix.value))),
)
const sources = computed(() => [
  { value: 'list', label: t('pageLayouts.specificList') },
  ...(props.multipleRows
    ? [
        { value: forYou, label: t('pageLayouts.forYou') },
        { value: because, label: t('pageLayouts.because') },
      ]
    : []),
  ...(automatic.value ? [{ value: 'automatic', label: t('pageLayouts.automatic') }] : []),
])
const mode = computed({
  get: () => (automatic.value ? 'automatic' : prefix.value || 'list'),
  set: (value) => {
    if (value === 'automatic') return
    updateSource.value = null
    if (value !== 'list') listGuid.value = null
    prefix.value = value === 'list' ? null : value
  },
})
</script>
