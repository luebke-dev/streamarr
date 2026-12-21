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

export function downloadLabelKey(phase) {
  switch (phase) {
    case 'probing':
      return 'playPage.probingFile'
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
