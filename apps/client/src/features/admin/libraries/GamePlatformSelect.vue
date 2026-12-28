<template>
  <q-select
    :model-value="values"
    :options="filtered"
    :disable="busy"
    :label="t('adminLibrary.choosePlatforms')"
    :hint="hint"
    stack-label
    :placeholder="values.length ? undefined : empty"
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
    @update:model-value="values = $event ?? []"
  />
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  platforms: { type: Array, required: true },
  hint: String,
  empty: String,
  busy: Boolean,
})
const values = defineModel({ type: Array, required: true })
const { t } = useI18n()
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
