<template>
  <q-card class="file-history column no-wrap">
    <q-card-section class="row items-center no-wrap q-pb-sm">
      <div class="col" style="min-width: 0">
        <h2 class="text-h6 q-ma-none">{{ t('acquisition.files.title') }}</h2>
        <div class="text-grey-5 ellipsis">{{ item.title }}</div>
      </div>
      <q-btn v-close-popup flat round icon="mdi-close" :aria-label="t('common.close')" />
    </q-card-section>
    <q-tabs
      v-model="tab"
      align="left"
      dense
      no-caps
      indicator-color="primary"
      :aria-label="t('acquisition.files.title')"
    >
      <q-tab name="events" :label="t('acquisition.files.events')" />
      <q-tab name="copies" :label="t('acquisition.files.copies') + ' · ' + copies" />
    </q-tabs>
    <q-separator />
    <q-card-section :key="tab" class="scroll" :aria-busy="loading">
      <q-banner v-if="error" class="text-negative" role="alert">{{
        t('adminSettings.errors.loadFailed')
      }}</q-banner>
      <div v-else-if="!rows.length && !loading" class="text-grey-5 q-py-md">
        {{ t(restorable ? 'acquisition.files.noCopies' : 'acquisition.files.empty') }}
      </div>
      <ol v-if="rows.length" class="timeline">
        <li v-for="row in rows" :key="row.guid">
          <div class="symbol">
            <q-icon :name="icons[row.event] || 'mdi-file-document-outline'" size="20px" />
          </div>
          <div class="event">
            <time class="text-caption text-grey-5" :datetime="row.at">{{ dateLabel(row.at) }}</time>
            <div class="text-weight-medium">
              {{ t('acquisition.files.eventsByType.' + eventType(row)) }}
            </div>
            <div v-if="row.media_item_guid !== item.guid" class="q-mt-xs text-grey-3">
              {{ row.title }}
            </div>
            <div v-if="row.name" class="file-name text-body2 text-grey-5">{{ row.name }}</div>
            <div v-if="row.status" class="text-caption text-grey-5">{{ row.status }}</div>
            <div v-if="row.restore_until" class="text-caption text-grey-4">
              {{
                t('acquisition.optimizedCopy', {
                  size: formatFileSize(row.saved_bytes),
                  until: dateLabel(row.restore_until),
                })
              }}
            </div>
            <div v-else-if="row.event === 'optimize'" class="facts">
              <span v-if="row.original_codec && row.codec && row.transcoded"
                >{{ row.original_codec }} → {{ row.codec }}</span
              >
              <span v-if="row.audio_removed">{{
                t('acquisition.files.audio', { count: row.audio_removed })
              }}</span>
              <span v-if="row.subtitles_removed">{{
                t('acquisition.files.subtitles', { count: row.subtitles_removed })
              }}</span>
              <span v-if="row.saved_bytes">{{
                t('acquisition.files.saved', { size: formatFileSize(row.saved_bytes) })
              }}</span>
            </div>
            <q-btn
              v-if="row.event === 'archive'"
              outline
              icon="mdi-restore"
              no-caps
              class="q-mt-sm"
              :disable="busy"
              :label="t('acquisition.restore')"
              @click="restore(row)"
            />
          </div>
        </li>
      </ol>
      <PageEndTrigger v-if="more && !loading && !error" @load="load(true)" />
      <div v-if="loading && !rows.length" class="flex flex-center q-py-lg">
        <q-spinner size="26px" />
      </div>
    </q-card-section>
  </q-card>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import { acquisitionRequest, useAcquisition } from './useAcquisition'

const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['restored'])
const { t, busy, call } = useAcquisition()
const { locale } = useI18n()
const $q = useQuasar()
const tab = ref('events')
const restorable = computed(() => tab.value === 'copies')
const copies = ref(0)
const icons = {
  download: 'mdi-download-outline',
  job: 'mdi-download',
  import: 'mdi-file-check-outline',
  failure: 'mdi-alert-circle-outline',
  missing: 'mdi-file-question-outline',
  manual_import: 'mdi-file-plus-outline',
  scan: 'mdi-folder-search-outline',
  upgrade: 'mdi-swap-horizontal',
  optimize: 'mdi-tune-variant',
  restore: 'mdi-restore',
  archive: 'mdi-file-restore-outline',
  favorite_cleanup: 'mdi-heart-off-outline',
  expired: 'mdi-trash-can-outline',
  duplicate: 'mdi-content-duplicate',
  removed: 'mdi-file-remove-outline',
  recovery_expired: 'mdi-clock-remove-outline',
}
const eventType = (row) =>
  row.event === 'optimize' && row.transcoded === false ? 'remux' : row.event
const dateLabel = (value) =>
  new Date(value).toLocaleString(locale.value, { dateStyle: 'medium', timeStyle: 'short' })

const { rows, loading, error, more, load, search } = usePagedRows(
  async (_, page, per_page, signal) => {
    const data = await acquisitionRequest('item/' + props.item.guid + '/history', {
      params: { page, per_page, restorable: restorable.value },
      signal,
    })
    if (!signal.aborted) copies.value = data.restorable
    return data
  },
  { enabled: () => !busy.value },
)
watch(restorable, () => search({}))
function restore(row) {
  $q.dialog({
    title: t('acquisition.restore'),
    message: t(row.restore_until ? 'acquisition.undoOptimization' : 'acquisition.restoreConfirm', {
      path: row.name,
    }),
    cancel: { label: t('common.cancel'), flat: true, noCaps: true },
    ok: { label: t('acquisition.restore'), noCaps: true },
  }).onOk(async () => {
    if (
      !busy.value &&
      (await call('item/' + row.media_item_guid + '/history/' + row.guid + '/restore', {}))
    )
      emit('restored')
  })
}
</script>

<style scoped>
.file-history {
  width: 640px;
  max-width: 96vw;
  max-height: 85dvh;
}
.timeline {
  list-style: none;
  padding: 0;
  margin: 0;
}
.timeline li {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr);
  gap: 12px;
  position: relative;
}
.timeline li:not(:last-child)::before {
  content: '';
  position: absolute;
  left: 16px;
  top: 34px;
  bottom: 0;
  width: 1px;
  background: rgba(255, 255, 255, 0.14);
}
.symbol {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.08);
}
.event {
  overflow-wrap: anywhere;
  padding-bottom: 22px;
}
.timeline li:last-child .event {
  padding-bottom: 0;
}
.facts {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.facts span {
  font-size: 12px;
  padding: 3px 7px;
  background: rgba(255, 255, 255, 0.07);
  border-radius: 6px;
}
</style>
