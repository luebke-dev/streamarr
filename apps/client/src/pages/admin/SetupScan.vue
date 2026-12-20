<template>
  <q-card flat bordered class="q-pa-lg">
    <h2 class="text-h5 q-mt-none">{{ t('setupGuide.scanTitle') }}</h2>
    <div role="status">
      <q-linear-progress v-if="waiting" indeterminate class="q-mb-md" />
      <p>{{ t('setupGuide.' + state) }}</p>
      <p v-if="state === 'scanEmpty'">{{ t('setupGuide.folderHint') }}</p>
    </div>
    <q-list separator>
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
      <q-btn
        v-if="['scanEmpty', 'scanFailed'].includes(state)"
        outline
        no-caps
        :label="t('setupGuide.libraries')"
        to="/admin/setup?step=libraries"
      />
      <q-btn flat no-caps :label="t('setupGuide.tasks')" to="/admin/tasks" />
      <q-btn unelevated no-caps color="primary" :label="t('setupGuide.done')" to="/" />
    </div>
  </q-card>
</template>

<script setup>
import { onMounted, onBeforeUnmount, computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { getTaskRun } from 'src/services/systemAdminService'
import { listMediaItems } from 'src/composables/useUnifiedMedia'

const props = defineProps({ runId: { type: String, required: true } })
const { t } = useI18n()
const items = ref([])
const state = ref('queued')
const waiting = computed(() => state.value === 'queued')
let timer
let stopped = false

async function check() {
  state.value = 'queued'
  try {
    const job = await getTaskRun(props.runId)
    if (stopped) return
    if (job.task_id !== 'scan_media_libraries') {
      state.value = 'scanUnknown'
    } else if (job.status === 'failed') {
      state.value = 'scanFailed'
    } else if (job.status === 'completed') {
      // The first scan can turn a previously empty, cached result into a full library.
      const result = await listMediaItems(
        { availability: 'local', include_children: true, per_page: 5 },
        { fresh: true },
      )
      items.value = result.items
      state.value = items.value.length ? 'scanReady' : 'scanEmpty'
    } else {
      timer = setTimeout(check, 3000)
    }
  } catch {
    state.value = 'scanUnknown'
  }
}
onMounted(check)
onBeforeUnmount(() => {
  stopped = true
  clearTimeout(timer)
})
</script>
