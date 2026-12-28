<template>
  <div v-if="jobs.length || jobsFailed || search" class="feature-section q-mt-md">
    <div class="row items-center q-col-gutter-md q-mb-sm">
      <div role="heading" aria-level="3" class="col text-subtitle1 text-weight-medium">
        {{ t(item ? 'assistant.forTitle' : 'assistant.recent') }}
      </div>
      <q-input
        v-if="!item"
        v-model="search"
        class="col-12 col-sm-6"
        outlined
        dense
        clearable
        :debounce="300"
        :label="t('assistant.find')"
        maxlength="100"
      >
        <template #prepend><q-icon name="mdi-magnify" /></template>
      </q-input>
    </div>
    <div v-if="!jobsFailed && !jobs.length && search" role="status">
      {{ t('assistant.noResults') }}
    </div>
    <div v-if="jobsFailed" role="alert">{{ t('adminSettings.errors.loadFailed') }}</div>
    <q-list separator>
      <q-item v-for="job in jobs" :key="job.guid" class="q-px-none">
        <q-item-section>
          <q-item-label>{{
            item ? job.language.toUpperCase() : job.title + ' · ' + job.language.toUpperCase()
          }}</q-item-label>
          <q-item-label caption
            >{{ job.model }} · {{ t('assistant.state.' + job.state) }}</q-item-label
          >
          <q-item-label v-if="job.error" caption class="text-warning">{{
            explain(job.error)
          }}</q-item-label>
        </q-item-section>
        <q-item-section side>
          <q-btn
            flat
            round
            :icon="pending(job) ? 'mdi-stop-circle-outline' : 'mdi-refresh'"
            :aria-label="[action(job), job.title, job.language].join(' · ')"
            :title="action(job)"
            :loading="managing === job.guid"
            :disable="!!managing || (!pending(job) && (dirty || !job.regenerable))"
            @click="manage(job)"
          />
        </q-item-section>
      </q-item>
    </q-list>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { assistantError, listTranslations, manageTranslation } from './assistantService'
const props = defineProps({
  active: { type: Boolean, default: true },
  item: { type: String, default: '' },
  dirty: Boolean,
  enabled: Boolean,
})
const { t, te } = useI18n()
const $q = useQuasar()
const search = ref('')
const explain = (code) => assistantError(code, t, te)
const jobs = ref([])
const jobsFailed = ref(false)
const managing = ref('')
const pending = (job) => ['queued', 'running'].includes(job.state)
const action = (job) => t(pending(job) ? 'common.cancel' : 'assistant.regenerate')

let generation = 0
async function refresh() {
  const current = ++generation
  try {
    const list = await listTranslations(props.item, search.value?.trim())
    if (current === generation) {
      jobs.value = list
      jobsFailed.value = false
    }
  } catch {
    if (current === generation) jobsFailed.value = true
  }
}
async function manage(job) {
  if (managing.value) return
  managing.value = job.guid
  try {
    await manageTranslation(job)
    await refresh()
  } catch (error) {
    $q.notify({ type: 'negative', message: explain(error.response?.data?.detail) })
  } finally {
    managing.value = ''
  }
}
watch(
  [() => props.active, () => props.item, search],
  ([active, item], [, previous]) => {
    ++generation
    if (item !== previous) jobs.value = []
    if (active) void refresh()
  },
  { immediate: true },
)
usePageRefresh(refresh, 15000, {
  enabled: () => props.active && (props.enabled || jobsFailed.value || jobs.value.some(pending)),
})

defineExpose({ refresh })
</script>
