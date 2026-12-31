// Play and availability use the same phase. Older servers only send a status.
export function readDownloadPhase(response) {
  return String(response?.download_phase || response?.download_status || response?.status || '')
    .trim()
    .toLowerCase()
    .replace(/[\s-]+/g, '_')
}

export function readDownloadProgress(value) {
  if (value == null) return null
  const progress = Number(value)
  if (!Number.isFinite(progress)) return null
  return Math.min(100, Math.max(0, progress))
}

// A completed lookup permits one new /play request. Only that request
// can claim a job after the normal download checks.
export function afterSearch(state, awaitingRelease) {
  return (
    awaitingRelease &&
    (state?.status === 'downloadable' ||
      (state?.status === 'downloading' && readDownloadPhase(state) === 'preparing'))
  )
}

export const processingIcons = {
  verifying: 'mdi-file-check-outline',
  recovering: 'mdi-download-network-outline',
  repairing: 'mdi-wrench-outline',
  waiting: 'mdi-timer-sand',
  extracting: 'mdi-archive-arrow-down-outline',
  finalizing: 'mdi-folder-move-outline',
}

export function downloadLabelKey(phase) {
  if (Object.hasOwn(processingIcons, phase)) return 'adminDownloads.statuses.' + phase
  switch (phase) {
    case 'probing':
      return 'playPage.probingFile'
    case 'indexer_denied':
      return 'playPage.indexerDenied'
    case 'retrying_submission':
      return 'playPage.downloadRetryingSubmission'
    case 'retrying_release':
    case 'retrying':
    case 'failed':
      return 'playPage.downloadStatusRetryingRelease'
    case 'searching':
      return 'playPage.downloadStatusSearching'
    case 'queued':
    case 'pending':
      return 'playPage.downloadStatusQueued'
    case 'paused':
      return 'playPage.downloadStatusPaused'
    case 'transferring':
    case 'in_progress':
    case 'downloading':
      return 'playPage.downloadStatusDownloading'
    case 'importing':
    case 'completed':
      return 'playPage.downloadStatusImporting'
    case 'preparing':
      return 'playPage.downloadStatusPreparing'
    default:
      return 'playPage.preparingStream'
  }
}
