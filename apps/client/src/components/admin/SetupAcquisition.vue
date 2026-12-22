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
    <p v-if="error" class="text-negative" role="alert">{{ t('setupGuide.failed') }}</p>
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
    <DownloadersPage embedded />
    <q-separator dark class="q-my-lg" />
  </div>
</template>
<script setup>
import { ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import DownloadersPage from 'src/pages/admin/DownloadersPage.vue'
import { listIndexers } from 'src/services/acquisitionAdminService'
import IndexerFormPage from 'src/pages/admin/IndexerFormPage.vue'
const { t } = useI18n()
const indexer = ref(null),
  indexers = ref([])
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
    indexers.value = await listIndexers()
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
