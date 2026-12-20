<template>
  <q-page class="q-pa-md">
    <div class="row items-center justify-between q-gutter-sm q-mb-md">
      <h1 class="text-h5 q-my-none">{{ t('sessionsPage.title') }}</h1>
      <div class="row items-center q-gutter-xs">
        <q-btn
          flat
          round
          icon="mdi-refresh"
          :aria-label="t('sessionsPage.refresh')"
          :loading="loading"
          @click="load"
        />
        <q-btn
          flat
          no-caps
          icon="mdi-broom"
          :label="t('sessionsPage.cleanup')"
          :loading="cleaning"
          @click="cleanup"
        >
          <q-tooltip>{{ t('sessionsPage.cleanupTooltip') }}</q-tooltip>
        </q-btn>
        <q-btn
          v-if="rows.some((row) => row.kind === 'transcode' && row.is_transcoding !== false)"
          flat
          color="negative"
          icon="mdi-stop"
          :label="t('sessionsPage.terminateAll')"
          no-caps
          @click="list.confirmTranscodes()"
        />
      </div>
    </div>
    <section class="admin-card">
      <div v-if="failed" class="q-pa-md text-warning" role="alert">
        {{ t('sessionsPage.loadError') }}
      </div>
      <q-skeleton v-else-if="!result" height="80px" />
      <template v-else>
        <div class="row items-center justify-between q-pa-md">
          <strong>{{ t('adminDashboard.activeStreams') }} · {{ rows.length }}</strong>
          <span class="text-grey-5">{{ t('sessionsPage.uniqueUsers') }} · {{ users }}</span>
        </div>
        <ActivePlaybackList
          ref="list"
          :rows="rows"
          :resources="result.resources"
          :unavailable="result.unavailable"
          @refresh="load"
        />
      </template>
    </section>
    <PlaybackHistory :version="version" />
  </q-page>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { Notify } from 'quasar'
import { getActivePlaybacks, cleanupSessions } from 'src/services/systemAdminService'
import { useInterval } from 'src/composables/useInterval'
import PlaybackHistory from './PlaybackHistory.vue'
import { usePlaybackEvents } from './usePlaybackEvents'
import ActivePlaybackList from './ActivePlaybackList.vue'

const { t } = useI18n()
const result = ref(null)
const list = ref(null)
const rows = computed(() => result.value?.sessions || [])
const users = computed(() => new Set(rows.value.map((row) => row.user_guid).filter(Boolean)).size)
const loading = ref(false)
const cleaning = ref(false)
const failed = ref(false)
let request = 0
const version = ref(0)
const connected = usePlaybackEvents(load)
let ticks = 0

async function load() {
  const id = ++request
  loading.value = true
  try {
    const data = await getActivePlaybacks()
    if (id === request) {
      result.value = data
      version.value++
      failed.value = false
    }
  } catch {
    if (id === request) {
      result.value = null
      failed.value = true
    }
  } finally {
    if (id === request) loading.value = false
  }
}
async function cleanup() {
  cleaning.value = true
  try {
    await cleanupSessions()
    await load()
  } catch {
    Notify.create({ type: 'negative', message: t('sessionsPage.cleanupError') })
  } finally {
    cleaning.value = false
  }
}
function refreshVisible() {
  if (!document.hidden && !loading.value) void load()
}
useInterval(
  () => {
    if (!connected.value || ticks++ % 3 === 0) refreshVisible()
  },
  5000,
  { immediate: true, runImmediately: true },
)
onMounted(() => document.addEventListener('visibilitychange', refreshVisible))
onUnmounted(() => document.removeEventListener('visibilitychange', refreshVisible))
</script>
