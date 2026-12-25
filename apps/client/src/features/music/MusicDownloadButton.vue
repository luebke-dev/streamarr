<template>
  <q-btn
    v-if="allowed"
    :outline="kind === 'album'"
    :round="kind !== 'album'"
    :flat="kind !== 'album'"
    size="md"
    :disable="busy || (!!transfer.id && !running)"
    :color="done ? 'positive' : kind === 'album' ? 'grey-7' : undefined"
    :icon="running ? 'mdi-stop' : done ? 'mdi-download-circle-outline' : 'mdi-download'"
    :aria-label="label"
    @click="toggle"
  >
    <q-circular-progress
      v-if="running"
      class="absolute-center"
      size="42px"
      color="primary"
      :value="percent"
      track-color="grey-8"
    />
    <q-tooltip>{{ label }}</q-tooltip>
  </q-btn>
</template>

<script setup>
import { computed, ref, onMounted, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { checkDownloads, offlineScope } from '../downloads/offlineLibrary'
import { canDownloadNatively } from 'src/platform/nativeOffline'
import { musicTransfer as transfer, savedMusicGroup, saveMusicGroup } from './offlineMusic'

const props = defineProps({
  kind: { type: String, required: true },
  guid: { type: String, required: true },
  title: { type: String, required: true },
  prepare: { type: Function, required: true },
})
const { t } = useI18n()
const $q = useQuasar()
const owner = offlineScope()
const busy = ref(false)
const allowed = ref(false)
const done = ref(false)
const running = computed(() => transfer.id === props.guid && transfer.owner === owner)
const percent = computed(() =>
  transfer.total
    ? Math.floor(((transfer.done + transfer.failed) * 100 + transfer.percent) / transfer.total)
    : 0,
)
const label = computed(() =>
  running.value
    ? t('audioPlayer.stopSaving', { count: transfer.done, total: transfer.total })
    : t(done.value ? 'audioPlayer.refreshOffline' : 'mediaDetail.download'),
)

onMounted(async () => {
  if (owner && canDownloadNatively())
    allowed.value = (await checkDownloads()) && owner === offlineScope()
})

watch([() => props.guid, allowed, running], async ([id, permitted, active], _, onCleanup) => {
  let stale = false
  onCleanup(() => {
    stale = true
  })
  done.value = false
  if (active || !permitted || owner !== offlineScope()) return
  const saved = await savedMusicGroup(id).catch(() => false)
  if (!stale) done.value = saved
})

async function toggle() {
  if (!owner || offlineScope() !== owner) return
  if (running.value) {
    transfer.stopping = true
    $q.notify({ message: t('audioPlayer.stopAfterTrack') })
    return
  }
  if (busy.value || transfer.id) return
  busy.value = true
  const { guid: id, title, kind } = props
  try {
    const tracks = await props.prepare()
    if (owner !== offlineScope() || id !== props.guid || transfer.id) return
    if (!tracks?.length) {
      $q.notify({ type: 'warning', message: t('audioPlayer.noLocalTracks') })
      return
    }
    const finish = saveMusicGroup({ id, title, kind, tracks })
    busy.value = false
    const result = await finish
    if (!result || offlineScope() !== owner) return
    $q.notify({
      type: result.failed ? 'warning' : 'info',
      message: t('audioPlayer.savedTracks', { count: result.done, total: result.total }),
    })
  } catch {
    if (offlineScope() === owner)
      $q.notify({ type: 'negative', message: t('mediaDetail.downloadFailed') })
  } finally {
    busy.value = false
  }
}
</script>
