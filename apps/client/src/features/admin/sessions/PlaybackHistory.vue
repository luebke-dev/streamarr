<template>
  <details class="admin-card q-pa-md q-mt-md" @toggle="toggle">
    <summary class="cursor-pointer">{{ t('sessionsPage.history') }}</summary>
    <div v-if="error" class="text-warning">{{ t('sessionsPage.loadError') }}</div>
    <div v-else-if="!rows.length" class="text-grey-5 q-pt-sm">
      {{ t('sessionsPage.emptyHistory') }}
    </div>
    <div v-for="row in rows" :key="row.guid" class="row items-center q-col-gutter-sm q-mt-sm">
      <div class="col-12 col-sm ellipsis">{{ row.message }}</div>
      <span class="text-grey-5">{{ new Date(row.created_at).toLocaleString() }}</span>
      <span>{{ formatTime(row.seconds) }}</span>
      <span :class="row.severity === 'error' ? 'text-negative' : 'text-teal-4'">{{
        t('sessionsPage.' + row.reason)
      }}</span>
    </div>
  </details>
</template>
<script setup>
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import { getActivityLogs } from 'src/features/admin/system/systemAdminService'
const props = defineProps({ version: Number })
const rows = ref([]),
  error = ref(false)
const { t } = useI18n()
let open = false
function toggle(event) {
  open = event.target.open
  void load()
}
async function load() {
  if (!open) return
  try {
    const { items } = await getActivityLogs({ event_type: 'playback.ended', per_page: 50 })
    rows.value = items.map((row) => {
      const data = JSON.parse(row.extra_data || '{}')
      return { ...row, seconds: data.duration_seconds, reason: data.reason }
    })
    error.value = false
  } catch {
    error.value = true
  }
}
watch(() => props.version, load)
</script>
