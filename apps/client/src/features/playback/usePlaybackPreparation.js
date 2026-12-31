import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDownloadPolling } from 'src/features/downloads/useDownloadPolling'

// The main player and the game companion resolve the same play actions. The
// native shell and the browser each negotiate just once per attempt.
export function usePlaybackPreparation({
  uuid,
  status = ref(''),
  loading = ref(false),
  errorMessage = ref(''),
  gamePlatform,
  isGame,
  onAvailable,
  onRequest,
}) {
  const { t } = useI18n()
  const qualityWarning = ref(null)
  const confirmedQuality = ref(null)
  const polling = useDownloadPolling({
    uuid,
    status,
    loading,
    gamePlatform,
    onAvailable,
    onUnavailable: (state) => {
      if (isGame?.() || ['request', 'restricted'].includes(state.status)) return onRequest()
      status.value = state.status === 'error' ? 'error' : 'no-release'
      errorMessage.value = state.status === 'error' ? t('playPage.progressUnavailable') : ''
    },
  })

  function showQualityWarning(warning) {
    if (!warning?.source_id || warning.source_id === confirmedQuality.value) return false
    qualityWarning.value = warning
    status.value = 'confirm_quality'
    loading.value = false
    return true
  }

  function acceptQuality() {
    const id = qualityWarning.value?.source_id
    if (!id || status.value !== 'confirm_quality' || loading.value) return
    confirmedQuality.value = id
    qualityWarning.value = null
    loading.value = true
    status.value = ''
    return onAvailable()
  }

  function handlePlayAction(response) {
    if (response.status === 'confirm_quality' && showQualityWarning(response.quality_warning))
      return
    if (response.status === 'request') return onRequest()
    loading.value = false
    if (
      ['searching', 'downloading'].includes(response.status) ||
      response.availability === 'downloadable'
    ) {
      status.value = 'downloading'
      polling.setDownloadState(response)
      polling.start()
      return
    }
    const missing =
      ['no-release', 'unavailable'].includes(response.status) ||
      response.availability === 'missing' ||
      response.message?.includes('No releases')
    status.value = missing ? 'no-release' : 'error'
    if (response.download_phase === 'probe_failed') errorMessage.value = t('playPage.probeFailed')
    else if (!missing) errorMessage.value = response.message || t('playPage.failedToStartPlayback')
  }

  function reset() {
    polling.stop()
    polling.reset()
    confirmedQuality.value = null
    qualityWarning.value = null
  }

  const screen = computed(() => ({
    loading: loading.value,
    status: status.value,
    errorMessage: errorMessage.value,
    qualityWarning: qualityWarning.value,
    downloadProgress: polling.downloadProgress.value,
    downloadPhase: polling.downloadPhase.value,
    downloadSpeed: polling.downloadSpeed.value,
  }))

  return {
    screen,
    startDownloadPolling: polling.start,
    reset,
    handlePlayAction,
    showQualityWarning,
    acceptQuality,
    confirmedQuality,
  }
}
