<template>
  <div>
    <q-select
      :model-value="null"
      :label="t('access.titleSearch')"
      outlined
      dense
      use-input
      :input-debounce="300"
      :options="matches"
      :option-label="title"
      :disable="busy"
      @filter="filter"
      @update:model-value="selected = $event"
      @filter-abort="cancel"
    >
      <template #prepend><q-icon name="mdi-magnify" /></template>
      <template #no-option
        ><q-item v-if="typed"
          ><q-item-section>{{ t('access.noMatch') }}</q-item-section></q-item
        ></template
      >
    </q-select>
    <p v-if="failed" class="text-warning text-caption" role="alert">{{ t('access.failed') }}</p>
    <div v-if="selected" class="choice">
      <strong>{{ title(selected) }}</strong>
      <div class="row justify-end q-gutter-xs">
        <q-btn
          dense
          flat
          round
          icon="mdi-close"
          :aria-label="t('common.cancel')"
          @click="selected = null"
        />
        <q-btn
          dense
          no-caps
          flat
          color="negative"
          :label="t('access.block')"
          :disable="busy"
          @click="choose(selected, 'block')"
        />
        <q-btn
          dense
          no-caps
          flat
          color="positive"
          :label="t('access.allow')"
          :disable="busy"
          @click="choose(selected, 'allow')"
        />
      </div>
    </div>
    <small>{{ t('access.ruleNote') }}</small>
    <q-list v-if="ids.length" separator>
      <q-item v-for="id in shown" :key="id" class="q-px-none">
        <q-item-section>
          <q-item-label>{{ labels[id] || (loading ? '…' : t('access.removed')) }}</q-item-label>
          <q-item-label caption :class="blocked(id) ? 'text-negative' : 'text-positive'">{{
            t(blocked(id) ? 'access.blocked' : 'access.allowed')
          }}</q-item-label>
        </q-item-section>
        <q-item-section side>
          <div class="row no-wrap">
            <q-btn
              flat
              dense
              round
              :icon="blocked(id) ? 'mdi-check' : 'mdi-cancel'"
              :aria-label="t(blocked(id) ? 'access.allow' : 'access.block')"
              :disable="busy"
              @click="set(id, blocked(id) ? 'allow' : 'block')"
            />
            <q-btn
              flat
              dense
              round
              icon="mdi-close"
              :aria-label="t('access.removeRule')"
              :disable="busy"
              @click="set(id, null)"
            />
          </div>
        </q-item-section>
      </q-item>
      <q-btn
        v-if="shown.length < ids.length"
        no-caps
        flat
        :label="t('access.more')"
        @click="limit += 25"
      />
    </q-list>
  </div>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { listMediaItems } from 'src/features/library/mediaApi'
import { formatYear } from 'src/shared/composables/useMediaFormatters'
const props = defineProps({
  rule: { type: Object, required: true },
  library: { type: String, required: true },
  busy: Boolean,
})
const emit = defineEmits(['change'])
const { t } = useI18n()
const matches = ref([]),
  selected = ref(null),
  labels = ref({}),
  typed = ref(false)
const failed = ref(false),
  loading = ref(false),
  limit = ref(25)
const ids = computed(() => [...(props.rule.allow || []), ...(props.rule.block || [])])
const shown = computed(() => ids.value.slice(0, limit.value))
const blocked = (id) => props.rule.block?.includes(id)
function title(item) {
  return [
    item.title,
    item.release_date && formatYear(item.release_date),
    item.show_title || item.album_title || item.artist_name,
  ]
    .filter(Boolean)
    .join(' · ')
}
function request(search, guids = []) {
  const params = new URLSearchParams({
    library_kind: props.library,
    include_children: 'true',
    per_page: 50,
    order_by: 'title',
    order_desc: 'false',
  })
  if (search) params.set('search_term', search)
  for (const id of guids) params.append('guids', id)
  return listMediaItems(params, { fresh: true })
}
let serial = 0
function cancel() {
  serial++
}
async function filter(text, update, abort) {
  const query = text.trim().slice(0, 200),
    seq = ++serial
  typed.value = !!query
  if (!query)
    return update(() => {
      matches.value = []
    })
  try {
    const result = await request(query)
    if (seq !== serial) return
    failed.value = false
    update(() => {
      matches.value = result.items || []
    })
  } catch {
    if (seq !== serial) return
    failed.value = true
    abort()
  }
}
watch(
  shown,
  async (values, _, cleanup) => {
    let stale = false
    cleanup(() => {
      stale = true
    })
    const missing = values.filter((id) => !labels.value[id])
    loading.value = !!missing.length
    try {
      while (missing.length && !stale) {
        const { items } = await request('', missing.splice(0, 50))
        if (!stale) for (const item of items) labels.value[item.guid] = title(item)
      }
    } catch {
      if (!stale) failed.value = true
    } finally {
      if (!stale) loading.value = false
    }
  },
  { immediate: true },
)
function choose(item, key) {
  labels.value[item.guid] = title(item)
  set(item.guid, key)
  selected.value = null
}
function set(id, decision) {
  const result = { allow: [], block: [] }
  for (const key of Object.keys(result)) {
    result[key] = (props.rule[key] || []).filter((value) => value !== id)
    if (key === decision) result[key].unshift(id)
  }
  emit('change', result)
}
</script>
<style scoped>
.choice {
  margin-top: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #ffffff0b;
  overflow-wrap: anywhere;
}
small {
  display: block;
  color: #aab1bb;
  line-height: 1.55;
  font-size: 12px;
  margin: 9px 0;
}
.q-item__label {
  overflow-wrap: anywhere;
}
</style>
