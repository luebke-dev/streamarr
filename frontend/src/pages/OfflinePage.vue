<template>
  <q-page class="q-pa-md">
    <div class="row items-center q-mb-lg">
      <q-btn round flat icon="mdi-arrow-left" to="/" :aria-label="$t('common.back')" />
      <h1 class="text-h5 q-my-none q-ml-sm">{{ $t('mediaDetail.downloadsTitle') }}</h1>
    </div>
    <section v-if="isAndroidApp() && owner && permitted" class="q-mb-lg">
      <q-toggle v-model="prefetch" :label="t('mediaDetail.nextDownload')" @update:model-value="savePreference" />
      <div v-if="prefetch" class="row q-col-gutter-md q-mt-xs">
        <q-select class="col-6" outlined dense :options="[1,2,3,5]" v-model="options.count"
          :label="t('mediaDetail.downloadCount')" @update:model-value="saveOption('count',$event)" />
        <q-select class="col-6" outlined dense :options="[2,5,10,20,50]" v-model="options.gb"
          :label="t('mediaDetail.downloadSpace')" @update:model-value="saveOption('gb',$event)" />
        <q-toggle v-model="options.cleanup" :label="t('mediaDetail.downloadCleanup')"
          @update:model-value="saveOption('cleanup',$event ? 1 : 0)" />
      </div>
    </section>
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
        <q-item-section avatar>
          <img
            v-if="item.cover"
            :src="item.cover"
            width="56"
            height="84"
            class="rounded-borders"
            alt=""
          />
          <q-icon v-else color="primary" name="mdi-play-circle" size="32px" />
        </q-item-section>
        <q-item-section>
          <q-item-label
            v-if="item.show_title && item.season_number != null && item.episode_number != null"
            caption
            >{{ item.show_title }} · S{{ item.season_number }}E{{
              item.episode_number
            }}</q-item-label
          >
          <q-item-label>{{ item.title }}</q-item-label>
          <q-item-label v-if="item.description" caption lines="2">{{
            item.description
          }}</q-item-label>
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
import { offlineCover } from 'src/utils/apiCacheStorage'
import { onMounted, onUnmounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useOfflineStore } from 'src/stores/offline'
import { listNativeDownloads, removeNativeDownload } from 'src/services/nativeOffline'
import {
  checkDownloads,
  offlineItems,
  describeDownload,
  offlineScope,
  forgetDownload,
  refreshDownloads,
} from 'src/services/offlineLibrary'

import { isAndroidApp } from 'src/utils/desktopPlatform'
import { prefetchEnabled, downloadOptions } from 'src/composables/useNextDownload'

const owner = offlineScope()
const prefetch = ref(prefetchEnabled(owner))
const permitted = ref(false)
const options = ref(downloadOptions(owner))
function saveOption(name, value) {
  if (owner && owner === offlineScope()) localStorage.setItem(owner + ':next-' + name, String(value))
}
function savePreference(value) {
  if (owner && owner === offlineScope()) localStorage.setItem(owner + ':next-wifi', value ? '1' : '0')
}
const items = ref([])
const loading = ref(true)
const store = useOfflineStore()
const q = useQuasar()
const { t } = useI18n()
let disposed = false
onUnmounted(() => {
  disposed = true
  for (const item of items.value) if (item.cover) URL.revokeObjectURL(item.cover)
})
onMounted(async () => {
  try {
    if (!(await checkDownloads()) || owner !== offlineScope()) return
    permitted.value = true
    const files = new Map((await listNativeDownloads()).map((file) => [file.mediaGuid, file.bytes]))
    try {
      await refreshDownloads(store, files)
    } catch (error) {
      if (error.response && error.response.status < 500) throw error
    }
    const downloads = offlineItems().filter((item) => files.has(item.key))
    const rows = await Promise.all(
      downloads.map(async (item) => ({
        ...(await describeDownload(item)),
        bytes: files.get(item.key),
        blob: await offlineCover(item.key),
      })),
    )
    if (disposed || owner !== offlineScope()) return
    items.value = rows.map(({ blob, ...item }) => ({
      ...item,
      cover: blob && URL.createObjectURL(blob),
    }))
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
      if (item.cover) URL.revokeObjectURL(item.cover)
      items.value = items.value.filter((entry) => entry.guid !== item.guid)
      if (navigator.onLine)
        await store.updateOfflineItem(item.guid, { status: 'removed' }).catch(() => {})
    },
  )
}
</script>
