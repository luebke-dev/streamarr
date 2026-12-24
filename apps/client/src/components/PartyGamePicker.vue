<template>
  <q-select
    v-model="selected"
    :label="label || t('party.pickGame')"
    :options="options"
    :loading="loading"
    dark
    outlined
    dense
    use-input
    clearable
    option-value="guid"
    option-label="title"
    input-debounce="240"
    :placeholder="selected ? undefined : t('party.searchGame')"
    @filter="filter"
  >
    <template #prepend><q-icon name="mdi-controller" /></template>
    <template #no-option>
      <q-item
        ><q-item-section>{{
          t(error ? 'party.loadError' : 'party.noGames')
        }}</q-item-section></q-item
      >
    </template>
    <template #option="{ itemProps, opt }">
      <q-item v-bind="itemProps">
        <q-item-section>
          <q-item-label>{{ opt.title }}</q-item-label>
          <q-item-label caption v-if="opt.year">{{ opt.year }}</q-item-label>
        </q-item-section>
      </q-item>
    </template>
  </q-select>
</template>

<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { listMediaItems } from 'src/composables/useUnifiedMedia'

defineProps({ label: String })
const selected = defineModel({ type: Object, default: null })
const { t } = useI18n()
const options = ref([])
const loading = ref(false)
const error = ref(false)
let version = 0

async function filter(text, update, abort) {
  const id = ++version
  loading.value = true
  error.value = false
  try {
    const { items } = await listMediaItems({
      media_type: 'GAMES',
      page: 1,
      per_page: 35,
      search_term: text.trim() || undefined,
    })
    if (id !== version) return abort()
    update(() => {
      options.value = items.filter((item) => !item.extra_data?.launcher)
    })
  } catch {
    if (id !== version) return abort()
    update(() => {
      error.value = true
      options.value = []
    })
  } finally {
    if (version === id) loading.value = false
  }
}
</script>
