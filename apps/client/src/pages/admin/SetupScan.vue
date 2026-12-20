<template>
  <q-page class="q-pa-md">
    <q-card flat bordered dark class="scan-panel q-pa-lg">
      <h2 class="text-h5 q-mt-none">{{ t('setupGuide.scanTitle') }}</h2>
      <div role="status">
        <q-linear-progress v-if="state === 'queued'" indeterminate class="q-mb-md" />
        <p>{{ t('setupGuide.' + state) }}</p>
      </div>
      <LibraryEmptyState
        v-if="['scanEmpty', 'scanFailed', 'scanCancelled'].includes(state)"
        after-scan
      />
      <q-list v-if="items.length" separator>
        <q-item
          v-for="item in items"
          :key="item.guid"
          clickable
          :to="'/media/' + item.guid"
          class="q-px-none"
        >
          <q-item-section>{{ item.title }}</q-item-section>
          <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
        </q-item>
      </q-list>
      <div class="row q-gutter-sm q-mt-md">
        <q-btn
          v-if="state === 'scanUnknown'"
          outline
          no-caps
          icon="mdi-refresh"
          :label="t('setupGuide.retry')"
          @click="check"
        />
        <q-btn flat no-caps :label="t('setupGuide.tasks')" to="/admin/tasks" />
        <q-btn unelevated no-caps color="primary" :label="t('setupGuide.done')" to="/" />
      </div>
    </q-card>
  </q-page>
</template>

<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { getTaskRun } from 'src/services/systemAdminService'
import { listMediaItems } from 'src/composables/useUnifiedMedia'
import { invalidateApiCache } from 'src/composables/useApiResponseCache'
import { libraryScanTask } from 'src/composables/useLibraryScan'
import LibraryEmptyState from 'src/components/LibraryEmptyState.vue'

const props = defineProps({ runId: { type: String, required: true } })
const { t } = useI18n()
const items = ref([])
const state = ref('queued')
let timer
let generation = 0

async function check() {
  const request = ++generation
  clearTimeout(timer)
  state.value = 'queued'
  items.value = []
  try {
    const job = await getTaskRun(props.runId)
    if (request !== generation) return
    if (job.task_id !== libraryScanTask) {
      state.value = 'scanUnknown'
    } else if (job.status === 'failed') {
      state.value = job.error === 'library_scan_already_running' ? 'scanBusy' : 'scanFailed'
    } else if (job.status === 'cancelled') {
      state.value = 'scanCancelled'
    } else if (job.status === 'completed') {
      await invalidateApiCache(['/api/page-layouts/', '/api/media'])
      const result = await listMediaItems(
        { availability: 'local', include_children: true, per_page: 5 },
        { fresh: true },
      )
      if (request !== generation) return
      items.value = result.items
      state.value = items.value.length ? 'scanReady' : 'scanEmpty'
    } else if (['queued', 'running'].includes(job.status)) {
      timer = setTimeout(check, 3000)
    } else {
      state.value = 'scanUnknown'
    }
  } catch {
    if (request === generation) state.value = 'scanUnknown'
  }
}
watch(() => props.runId, check, { immediate: true })
onBeforeUnmount(() => {
  generation++
  clearTimeout(timer)
})
</script>

<style scoped>
.scan-panel {
  max-width: 720px;
  margin: 0 auto;
}
</style>
