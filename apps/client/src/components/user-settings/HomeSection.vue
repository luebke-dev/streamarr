<template>
  <q-card class="q-mb-lg" flat bordered>
    <q-card-section>
      <div class="text-h6">{{ t('settings.home') }}</div>
      <p class="text-body2 text-grey-6 q-mt-sm">{{ t('settings.homeHint') }}</p>
      <q-linear-progress v-if="loading" indeterminate />
      <q-banner v-else-if="failed" class="text-negative">{{ t('settings.homeError') }}</q-banner>
      <p v-else-if="!rows.length">{{ t('settings.noHomeRows') }}</p>
      <q-list v-if="rows.length">
        <q-item v-for="(row, i) in rows" :key="row.guid">
          <q-item-section>
            <q-checkbox
              :model-value="!hidden.includes(row.guid)"
              :label="row.title || getSectionLabel(row.section_type, t)"
              @update:model-value="toggle(row.guid)"
            />
          </q-item-section>
          <q-item-section side>
            <div class="row no-wrap">
              <q-btn
                flat
                round
                icon="mdi-chevron-up"
                :aria-label="t('pageLayouts.moveUp')"
                :disable="i === 0"
                @click="move(i, -1)"
              />
              <q-btn
                flat
                round
                icon="mdi-chevron-down"
                :aria-label="t('pageLayouts.moveDown')"
                :disable="i === rows.length - 1"
                @click="move(i, 1)"
              />
            </div>
          </q-item-section>
        </q-item>
      </q-list>
    </q-card-section>
    <q-card-actions v-if="rows.length" align="right">
      <span v-if="saved && !dirty" role="status" class="text-positive q-mr-sm">{{
        t('common.saved')
      }}</span>
      <q-btn flat no-caps :label="t('common.reset')" @click="reset" />
      <q-btn
        color="primary"
        no-caps
        :loading="saving"
        :disable="!dirty || rows.every((r) => hidden.includes(r.guid))"
        :label="t('common.save')"
        @click="save"
      />
    </q-card-actions>
  </q-card>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { fetchPageLayoutViaApi } from 'src/services/userMediaService'
import { getSectionLabel } from 'src/components/sections/sectionRegistry'
import { arrangeHome, readHomePreferences, saveHomePreferences } from 'src/services/homeSections'
const { t } = useI18n()
const loading = ref(true)
const saved = ref(false)
const rows = ref([]),
  hidden = ref([]),
  saving = ref(false),
  failed = ref(false),
  dirty = ref(false)
let original = [],
  prefs = {}
onMounted(async () => {
  try {
    const [layout, custom] = await Promise.all([
      fetchPageLayoutViaApi('/api/page-layouts/slug/home/rendered'),
      readHomePreferences(),
    ])
    original = (layout.data.sections || [])
      .filter((s) => s.is_enabled)
      .sort((a, b) => a.order_index - b.order_index)
    prefs = custom
    rows.value = arrangeHome(original, prefs, true)
    hidden.value = Array.isArray(prefs.hidden) ? [...prefs.hidden] : []
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
})
function toggle(id) {
  hidden.value = hidden.value.includes(id)
    ? hidden.value.filter((v) => v !== id)
    : [...hidden.value, id]
  dirty.value = true
}
function move(i, delta) {
  rows.value.splice(i + delta, 0, rows.value.splice(i, 1)[0])
  dirty.value = true
}
function reset() {
  rows.value = [...original]
  hidden.value = []
  dirty.value = true
}
async function save() {
  saved.value = false
  saving.value = true
  failed.value = false
  dirty.value = false
  const order = rows.value.map((r) => r.guid)
  try {
    await saveHomePreferences({
      ...prefs,
      order: order.every((id, i) => original[i].guid === id) ? [] : order,
      hidden: hidden.value,
    })
    saved.value = true
  } catch {
    failed.value = true
    dirty.value = true
  } finally {
    saving.value = false
  }
}
</script>
