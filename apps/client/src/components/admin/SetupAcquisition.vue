<template>
  <div>
    <div class="row items-center justify-between q-mb-sm">
      <h3 class="text-h6 q-ma-none">{{ t('adminIndexers.title') }}</h3>
      <q-btn
        outline
        no-caps
        icon="mdi-plus"
        :label="t('adminIndexers.addIndexer')"
        @click="indexer = {}"
      />
    </div>
    <q-list dark separator>
      <q-item v-for="row in indexers" :key="row.guid" clickable @click="indexer = row">
        <q-item-section>{{ row.label }}</q-item-section>
        <q-item-section side>{{ row.type }}</q-item-section>
        <q-item-section side><q-icon name="mdi-pencil-outline" /></q-item-section>
      </q-item>
    </q-list>
    <q-dialog :model-value="!!indexer" persistent>
      <q-card dark class="indexer-editor">
        <IndexerFormPage v-if="indexer" embedded :indexer-id="indexer.guid" @close="closeIndexer" />
      </q-card>
    </q-dialog>
    <q-separator dark class="q-my-lg" />
    <InternalDownloaders :downloaders="downloaders" @adopt="editor.open($event)" />
    <h3 class="text-h6 q-mt-lg q-mb-sm">{{ t('adminDownloaders.title') }}</h3>
    <p v-if="error" class="text-negative" role="alert">{{ t('setupGuide.failed') }}</p>
    <q-list dark separator>
      <q-item v-for="row in downloaders" :key="row.guid" clickable @click="editor.open(row)">
        <q-item-section
          ><q-item-label>{{ row.label }}</q-item-label
          ><q-item-label caption class="text-grey-5">{{ row.host }}</q-item-label></q-item-section
        >
        <q-item-section side><q-icon name="mdi-pencil-outline" /></q-item-section>
      </q-item>
    </q-list>
    <q-btn
      outline
      no-caps
      class="q-my-md"
      icon="mdi-plus"
      :label="t('adminDownloaders.addDownloader')"
      @click="editor.open()"
    />
    <DownloaderDialog ref="editor" @saved="load" />
    <q-separator dark class="q-my-lg" />
  </div>
</template>
<script setup>
import { ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import InternalDownloaders from './InternalDownloaders.vue'
import { listIndexers, listDownloaders } from 'src/services/acquisitionAdminService'
import DownloaderDialog from './DownloaderDialog.vue'
import IndexerFormPage from 'src/pages/admin/IndexerFormPage.vue'
const { t } = useI18n()
const indexer = ref(null),
  editor = ref(null),
  indexers = ref([]),
  downloaders = ref([])
const loading = ref(false),
  error = ref(false)
function closeIndexer() {
  indexer.value = null
  load()
}
async function load() {
  if (loading.value) return
  loading.value = true
  error.value = false
  try {
    const [i, d] = await Promise.all([listIndexers(), listDownloaders()])
    indexers.value = i
    downloaders.value = d
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>
<style scoped>
.indexer-editor {
  width: 760px;
  max-width: 95vw;
}
.q-item__label {
  overflow-wrap: anywhere;
}
</style>
