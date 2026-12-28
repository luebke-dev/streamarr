<template>
  <q-expansion-item
    v-model="open"
    header-class="q-px-none"
    icon="mdi-folder-outline"
    :label="t('installations.' + section)"
    :caption="summary"
  >
    <div class="q-pb-sm">
      <div v-if="hash" class="text-caption">
        SHA-256 <code>{{ hash }}</code>
      </div>
      <q-input
        outlined
        dense
        clearable
        v-model="search"
        :debounce="300"
        :label="t('common.search')"
        maxlength="512"
        class="q-my-sm"
      />
      <q-linear-progress v-if="busy" indeterminate />
      <div role="alert" v-if="failed" class="text-warning">
        {{ t('installations.unavailable') }}
      </div>
      <div v-for="file in files" :key="file.path" class="q-py-xs">
        <div class="row items-start q-col-gutter-xs">
          <div class="col" dir="auto">{{ file.path }}</div>
          <div class="text-caption">{{ formatFileSize(file.size) }}</div>
        </div>
        <div class="text-caption" :class="file.kind === 'missing' ? 'text-warning' : 'text-grey-5'">
          <span v-if="file.optional">{{ t('installations.optional') }} · </span>
          {{ file.kind === 'missing' ? t('installations.missing') : file.kind }}
          <code v-if="file.sha256">{{ file.sha256 }}</code>
        </div>
      </div>
      <div v-if="!busy && !failed && !total" class="text-caption">
        {{ t('installations.noFiles') }}
      </div>
      <q-pagination
        v-if="total > size"
        v-model="page"
        :max="Math.ceil(total / size)"
        input
        :disable="busy"
        class="justify-end"
      />
    </div>
  </q-expansion-item>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import { readFiles } from './installationService'
const props = defineProps({
  job: { type: Object, required: true },
  section: { type: String, required: true },
})
const { t } = useI18n()
const open = ref(false)
const busy = ref(false)
const failed = ref(false)
const search = ref('')
const files = ref([])
const page = ref(1)
const total = ref(0)
const size = 10
const hash = computed(() => (props.section === 'package' ? props.job.stamp : props.job.result))
const summary = computed(
  () =>
    t('installations.count', { n: props.job[props.section].count }) +
    ' · ' +
    formatFileSize(props.job[props.section].bytes),
)
watch(search, () => {
  page.value = 1
})
watch(
  [open, search, page, hash, () => (props.job.phase === 'waiting' ? props.job.version : null)],
  async ([visible], _, onCleanup) => {
    let stale = false
    onCleanup(() => {
      stale = true
    })
    files.value = []
    total.value = 0
    if (!visible) return
    busy.value = true
    failed.value = false
    try {
      const data = await readFiles(
        props.job.id,
        props.section,
        search.value || '',
        (page.value - 1) * size,
        size,
      )
      if (stale) return
      if (data.attempt !== props.job.attempt) {
        failed.value = true
        return
      }
      files.value = data.items
      total.value = data.total
    } catch {
      if (!stale) failed.value = true
    } finally {
      if (!stale) busy.value = false
    }
  },
)
</script>
