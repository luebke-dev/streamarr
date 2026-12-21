<template>
  <q-page class="q-pa-md">
    <div class="text-h4 q-mb-md">{{ $t('adminDownloaders.title') }}</div>
    <div class="text-subtitle1 text-grey-7 q-mb-lg">{{ $t('adminDownloaders.subtitle') }}</div>

    <q-card flat bordered class="q-mb-lg">
      <q-card-section>
        <InternalDownloaders :downloaders="allDownloaders" @adopt="editor.open($event)" />
      </q-card-section>
    </q-card>
    <q-card flat bordered>
      <q-card-section>
        <div class="row q-col-gutter-md q-mb-md">
          <div class="col-12 col-md-6">
            <q-input v-model="filter" :label="$t('common.search')" outlined dark dense clearable>
              <template v-slot:prepend>
                <q-icon name="mdi-magnify" />
              </template>
            </q-input>
          </div>

          <div class="col-12 col-md-6 text-right">
            <q-btn
              color="primary"
              icon="mdi-plus"
              :label="$t('adminDownloaders.addDownloader')"
              @click="editor.open()"
              unelevated
            />
          </div>
        </div>

        <q-table
          flat
          bordered
          dark
          ref="tableRef"
          :rows="rows"
          :columns="columns"
          row-key="guid"
          v-model:pagination="pagination"
          :loading="loading"
          binary-state-sort
          :rows-per-page-options="[10, 25, 50, 100]"
          @request="onRequest"
        >
          <template v-slot:body-cell-type="props">
            <q-td :props="props">
              <q-chip :label="props.value" size="sm" color="primary" text-color="white" />
            </q-td>
          </template>

          <template v-slot:body-cell-ssl="props">
            <q-td :props="props">
              <q-icon
                :name="props.value ? 'mdi-check-circle' : 'mdi-cancel'"
                :color="props.value ? 'positive' : 'negative'"
                size="sm"
              />
            </q-td>
          </template>

          <template v-slot:body-cell-verify_ssl="props">
            <q-td :props="props">
              <q-icon
                :name="props.value ? 'mdi-check-circle' : 'mdi-cancel'"
                :color="props.value ? 'positive' : 'negative'"
                size="sm"
              />
            </q-td>
          </template>

          <template v-slot:body-cell-actions="props">
            <q-td :props="props">
              <q-btn
                flat
                dense
                round
                icon="mdi-pencil"
                color="primary"
                size="sm"
                @click="editor.open(props.row)"
              >
                <q-tooltip>{{ $t('common.edit') }}</q-tooltip>
              </q-btn>
              <q-btn
                flat
                dense
                round
                icon="mdi-delete"
                color="negative"
                size="sm"
                @click="confirmDelete(props.row)"
              >
                <q-tooltip>{{ $t('common.delete') }}</q-tooltip>
              </q-btn>
            </q-td>
          </template>
        </q-table>
      </q-card-section>
    </q-card>

    <DownloaderDialog ref="editor" @saved="onSaved" />
    <!-- Delete Confirmation Dialog -->
    <ConfirmDeleteDialog
      v-model="showDeleteDialog"
      :message="$t('adminDownloaders.confirmDelete')"
      :loading="deleting"
      @confirm="deleteDownloader"
    />
  </q-page>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import {
  listDownloaders,
  deleteDownloader as deleteDownloaderRequest,
} from 'src/services/acquisitionAdminService'
import { useI18n } from 'vue-i18n'
import InternalDownloaders from 'src/components/admin/InternalDownloaders.vue'
import DownloaderDialog from 'src/components/admin/DownloaderDialog.vue'
import { useAdminCrudList } from 'src/composables/useAdminCrudList'
import { useCachedClientPagination } from 'src/composables/useCachedClientPagination'
import ConfirmDeleteDialog from 'src/components/ConfirmDeleteDialog.vue'
const { t } = useI18n()
const allDownloaders = ref([])

const { paginate: paginateDownloaders, invalidate: invalidateDownloadersCache } =
  useCachedClientPagination({
    loadAll: async () => {
      allDownloaders.value = await listDownloaders()
      return allDownloaders.value
    },
    matchFilter: (row, needle) =>
      (row.label && row.label.toLowerCase().includes(needle)) ||
      (row.host && row.host.toLowerCase().includes(needle)) ||
      (row.type && row.type.toLowerCase().includes(needle)),
  })

const {
  tableRef,
  rows,
  filter,
  loading,
  pagination,
  onRequest,
  refresh,
  showDeleteDialog,
  deleting,
  confirmDelete,
  performDelete: deleteDownloader,
} = useAdminCrudList({
  fetchPage: paginateDownloaders,
  deleteItem: async (downloader) => {
    await deleteDownloaderRequest(downloader.guid)
    invalidateDownloadersCache()
  },
  errorContext: 'downloaders',
})

const columns = computed(() => [
  {
    name: 'label',
    required: true,
    label: t('adminDownloaders.columns.label'),
    align: 'left',
    field: 'label',
    format: (val) => `${val}`,
    sortable: true,
  },
  {
    name: 'host',
    align: 'left',
    label: t('adminDownloaders.columns.host'),
    field: 'host',
    sortable: true,
  },
  {
    name: 'type',
    align: 'left',
    label: t('adminDownloaders.columns.type'),
    field: 'type',
    sortable: true,
  },
  {
    name: 'ssl',
    align: 'center',
    label: t('adminDownloaders.columns.ssl'),
    field: 'ssl',
    sortable: true,
  },
  {
    name: 'verify_ssl',
    align: 'center',
    label: t('adminDownloaders.columns.verifySSL'),
    field: 'verify_ssl',
    sortable: true,
  },
  {
    name: 'created_at',
    align: 'left',
    label: t('adminDownloaders.columns.created'),
    field: 'created_at',
    format: (val) => new Date(val).toLocaleDateString(),
    sortable: true,
  },
  {
    name: 'actions',
    align: 'center',
    label: t('common.actions'),
    field: 'actions',
  },
])

const editor = ref(null)
function onSaved() {
  invalidateDownloadersCache()
  refresh()
}
onMounted(refresh)
</script>
