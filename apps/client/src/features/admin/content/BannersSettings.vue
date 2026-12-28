<template>
  <div class="banners">
    <FloatingAddButton :label="t('adminBanners.createBanner')" @click="editing = {}" />
    <q-banner v-if="error" class="text-negative" role="alert">{{
      t('adminBanners.loadError')
    }}</q-banner>
    <div v-else-if="!rows.length && !loading" class="text-grey-5 q-py-md">
      {{ t('adminBanners.empty') }}
    </div>
    <div v-if="rows.length" class="banner-list" role="list">
      <EntryCard
        v-for="banner in rows"
        :key="banner.guid"
        :label="banner.title"
        :icon="getBannerIcon(banner.banner_type)"
        @edit="editing = banner"
        @remove="confirmDelete(banner)"
      >
        <template #badge>
          <q-badge outline :color="getTypeColor(banner.banner_type)">{{
            t('adminBanners.types.' + banner.banner_type)
          }}</q-badge>
        </template>
        <template #caption>
          <q-item-label caption lines="2" class="message">{{ banner.message }}</q-item-label>
          <q-item-label v-if="banner.start_date" caption
            >{{ t('adminBanners.startDate') }} ·
            {{ formatDateTime(banner.start_date) }}</q-item-label
          >
          <q-item-label v-if="banner.end_date" caption
            >{{ t('adminBanners.endDate') }} · {{ formatDateTime(banner.end_date) }}</q-item-label
          >
          <q-toggle
            dense
            class="q-mt-sm"
            :label="t('adminBanners.isActive')"
            :aria-label="t('adminBanners.isActive') + ' ' + banner.title"
            :disable="busy.has(banner.guid)"
            :model-value="banner.is_active"
            @update:model-value="toggleActive(banner, $event)"
          />
        </template>
      </EntryCard>
    </div>
    <PageEndTrigger v-if="more && !loading && !error" @load="load(true)" />
    <q-linear-progress v-if="loading && (!rows.length || more)" class="q-mt-sm" indeterminate />
    <BannerEditorDialog v-if="editing" :banner="editing" @close="editing = null" @saved="saved" />
    <ConfirmDeleteDialog
      v-model="showDeleteDialog"
      :message="t('adminBanners.deleteConfirm')"
      :loading="deleting"
      @confirm="performDelete"
    >
      <q-card-section class="q-pt-none text-grey-5 text-break">{{
        itemToDelete?.title
      }}</q-card-section>
    </ConfirmDeleteDialog>
  </div>
</template>
<script setup>
import { reactive, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { usePagedRows } from 'src/shared/composables/usePagedRows'
import { useListDelete } from 'src/shared/composables/useResourceList'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import FloatingAddButton from 'src/shared/components/lists/FloatingAddButton.vue'
import { getTypeColor, getBannerIcon } from 'src/features/notifications/banner'
import { useBannerStore } from 'src/features/notifications/banners'
import { getBanners, updateBanner, deleteBanner } from './contentAdminService'
import BannerEditorDialog from './BannerEditorDialog.vue'

const { t, locale } = useI18n()
const $q = useQuasar()
const banners = useBannerStore()
const editing = ref(null)
const busy = reactive(new Set())
const formatDateTime = (date) =>
  new Date(date).toLocaleString(locale.value, { dateStyle: 'medium', timeStyle: 'short' })
const { rows, loading, more, error, load, refresh } = usePagedRows(
  (_, page, per_page, signal) => getBanners({ page, per_page }, signal),
  { enabled: () => !editing.value && !busy.size && !showDeleteDialog.value },
)
function refreshBanners() {
  return Promise.all([refresh(), banners.fetchActiveBanners()])
}
const { showDeleteDialog, itemToDelete, deleting, confirmDelete, performDelete } = useListDelete({
  deleteItem: (row) => deleteBanner(row.guid),
  errorContext: 'banners',
  refresh: refreshBanners,
  onError: () => $q.notify({ type: 'negative', message: t('adminBanners.deleteError') }),
})
function saved() {
  editing.value = null
  void refreshBanners()
}
async function toggleActive(banner, is_active) {
  if (busy.has(banner.guid)) return
  busy.add(banner.guid)
  try {
    await updateBanner(banner.guid, { is_active })
    await refreshBanners()
  } catch {
    $q.notify({ type: 'negative', message: t('adminBanners.saveError') })
  } finally {
    busy.delete(banner.guid)
  }
}
</script>
<style scoped>
.banners {
  padding-bottom: 76px;
}
.banner-list {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}
.message {
  overflow-wrap: anywhere;
}
</style>
