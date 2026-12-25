<template>
  <section class="q-pa-md">
    <div class="row items-center q-mb-md">
      <h1 class="text-h5 q-my-none">{{ t('mediaDetail.downloadReady') }}</h1>
      <q-space />
      <q-btn round flat icon="mdi-refresh" :aria-label="t('callback.retry')" @click="retry" />
    </div>
    <q-spinner v-if="loading" />
    <p v-else-if="!items.length">{{ t('mediaDetail.emptyDownloads') }}</p>
    <OfflineMusicGroups v-else :items="items" :owner="owner" @remove="remove" />
    <div v-if="posters.length" class="local-posters">
      <div v-for="item in posters" :key="item.guid">
        <PosterCard
          :media="item"
          :image-url="item.cover"
          :type="item.type === 'episode' ? 'show' : item.type"
          :title="item.show_title || item.title"
          :subtitle="item.show_title ? item.title : ''"
          :couch-id="item.guid"
          @click="play(item)"
        />
        <div class="ellipsis text-weight-medium">{{ item.show_title || item.title }}</div>
        <div v-if="item.show_title" class="ellipsis text-caption">
          <span v-if="item.season_number != null && item.episode_number != null">
            S{{ item.season_number }}E{{ item.episode_number }} ·
          </span>
          {{ item.title }}
        </div>
        <div class="row items-center">
          <q-btn
            flat
            no-caps
            :icon="item.type === 'book' ? 'mdi-book-open' : 'mdi-play'"
            :label="t(item.type === 'book' ? 'common.read' : 'common.watch')"
            @click="play(item)"
          />
          <q-space />
          <q-btn
            flat
            round
            icon="mdi-delete-outline"
            :aria-label="t('mediaDetail.removeDownload')"
            @click="remove(item)"
          />
        </div>
      </div>
    </div>
  </section>
</template>
<script setup>
import { useRouter } from 'vue-router'
import PosterCard from 'src/features/library/artwork/PosterCard.vue'
import { offlineCover } from 'src/shared/api/apiCacheStorage'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import OfflineMusicGroups from 'src/features/music/OfflineMusicGroups.vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useOfflineStore } from 'src/features/downloads/offline'
import { listNativeDownloads, removeNativeDownload } from 'src/platform/nativeOffline'
import {
  checkDownloads,
  offlineItems,
  describeDownload,
  offlineScope,
  forgetDownload,
  refreshDownloads,
} from 'src/features/downloads/offlineLibrary'

const owner = offlineScope()
const router = useRouter()
function play(item) {
  if (owner !== offlineScope()) return
  router.push({ name: 'play', params: { id: item.guid }, query: { type: item.type, offline: '1' } })
}
function retry() {
  window.location.reload()
}
const items = ref([])
const posters = computed(() => items.value.filter((item) => item.type !== 'music'))
const loading = ref(true)
const store = useOfflineStore()
const q = useQuasar()
const { t } = useI18n()
let disposed = false
onUnmounted(() => {
  window.removeEventListener('online', retry)
  disposed = true
  for (const item of items.value) if (item.cover) URL.revokeObjectURL(item.cover)
})
onMounted(async () => {
  window.addEventListener('online', retry)
  try {
    if (!(await checkDownloads()) || owner !== offlineScope()) return
    const files = new Map((await listNativeDownloads()).map((file) => [file.mediaGuid, file.bytes]))
    try {
      if (navigator.onLine) await refreshDownloads(store, files)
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
      ...(item.type === 'music' && { blob }),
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
      if (owner !== offlineScope()) return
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

<style scoped>
.local-posters {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(158px, 100%), 1fr));
  gap: 16px;
}
.local-posters > div {
  min-width: 0;
}
</style>
