<template>
  <q-page class="q-pa-md">
    <div class="row items-center q-mb-lg">
      <q-btn round flat icon="mdi-arrow-left" to="/" :aria-label="$t('common.back')" />
      <h1 class="text-h5 q-my-none q-ml-sm">{{ $t('mediaDetail.downloadsTitle') }}</h1>
    </div>
    <q-spinner v-if="loading" />
    <p v-else-if="!items.length" class="text-grey-5 q-pa-md">
      {{ $t('mediaDetail.emptyDownloads') }}
    </p>
    <q-list separator>
      <q-item
        v-for="item in items"
        :key="item.guid"
        clickable
        :to="{ path: '/offline/play/' + item.guid, query: { type: item.type, offline: '1' } }"
      >
        <q-item-section avatar
          ><q-icon color="primary" name="mdi-play-circle" size="32px"
        /></q-item-section>
        <q-item-section>
          <q-item-label>{{ item.title }}</q-item-label>
          <q-item-label caption>{{ Math.ceil(item.bytes / 1048576) }} MB</q-item-label>
        </q-item-section>
        <q-item-section side>
          <q-btn
            flat
            round
            icon="mdi-delete-outline"
            :aria-label="$t('mediaDetail.removeDownload')"
            @click.stop.prevent="remove(item)"
          />
        </q-item-section>
      </q-item>
    </q-list>
  </q-page>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useOfflineStore } from 'src/stores/offline'
import { listNativeDownloads, removeNativeDownload } from 'src/services/nativeOffline'
import {
  checkDownloads,
  offlineItems,
  forgetDownload,
  refreshDownloads,
} from 'src/services/offlineLibrary'

const items = ref([])
const loading = ref(true)
const store = useOfflineStore()
const q = useQuasar()
const { t } = useI18n()
onMounted(async () => {
  try {
    if (!(await checkDownloads())) return
    const files = new Map((await listNativeDownloads()).map((file) => [file.mediaGuid, file.bytes]))
    await refreshDownloads(store, files)
    items.value = offlineItems()
      .filter((item) => files.has(item.key))
      .map((item) => ({ ...item, bytes: files.get(item.key) }))
  } catch {
    q.notify({ type: 'negative', message: t('mediaDetail.downloadFailed') })
  } finally {
    loading.value = false
  }
})

function remove(item) {
  q.dialog({ title: t('mediaDetail.removeDownload'), message: item.title, cancel: true }).onOk(
    async () => {
      await removeNativeDownload(item.key)
      forgetDownload(item.guid)
      items.value = items.value.filter((entry) => entry.guid !== item.guid)
      if (navigator.onLine)
        await store.updateOfflineItem(item.guid, { status: 'removed' }).catch(() => {})
    },
  )
}
</script>
