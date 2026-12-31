import { processingIcons } from 'src/features/downloads/downloadPhase'

/**
 * Shared download-status presentation maps for the admin area.
 *
 * Centralizing the status -> Quasar color/icon mapping here keeps the admin
 * dashboard and the downloads page from drifting apart (a download must show
 * the same color everywhere, and a newly added status must resolve in every
 * consumer instead of silently falling back to grey).
 */
// The backend stores mixed-case statuses ("Downloading", "Imported"), so every
// lookup normalises first - the previous maps were keyed lowercase only and a
// capitalised status silently fell through to grey + "?".
export const DOWNLOAD_STATUS_KEYS = [
  ...Object.keys(processingIcons),
  'pending',
  'queued',
  'downloading',
  'in_progress',
  'paused',
  'importing',
  'completed',
  'imported',
  'failed',
  'cancelled',
]

export const DOWNLOAD_STATUS_COLORS = {
  pending: 'grey-7',
  queued: 'grey-7',
  downloading: 'info',
  in_progress: 'info',
  paused: 'orange',
  importing: 'amber',
  completed: 'positive',
  imported: 'positive',
  failed: 'negative',
  cancelled: 'grey-8',
}

export const DOWNLOAD_STATUS_ICONS = {
  ...processingIcons,
  pending: 'mdi-timer-sand',
  queued: 'mdi-clock-outline',
  downloading: 'mdi-download',
  in_progress: 'mdi-progress-download',
  paused: 'mdi-pause',
  importing: 'mdi-import',
  completed: 'mdi-check',
  imported: 'mdi-check',
  failed: 'mdi-alert',
  cancelled: 'mdi-cancel',
}

const normalize = (status) => String(status || '').toLowerCase()

export const downloadStatusColor = (status) =>
  Object.hasOwn(processingIcons, normalize(status))
    ? 'teal-4'
    : DOWNLOAD_STATUS_COLORS[normalize(status)] || 'grey-7'

export const downloadStatusIcon = (status) =>
  DOWNLOAD_STATUS_ICONS[normalize(status)] || 'mdi-progress-question'

export const isKnownStatus = (status) => DOWNLOAD_STATUS_KEYS.includes(normalize(status))

// Keep the job status for pause, resume and import. During processing the
// bar represents the current phase only, never the NZB including spare PAR2.
export function presentDownload(job) {
  const phase = job.processing?.phase
  if (
    !['downloading', 'in_progress'].includes(normalize(job.status)) ||
    !Object.hasOwn(processingIcons, phase)
  )
    return job
  const { progress, processed_bytes, total_bytes } = job.processing
  return {
    ...job,
    phase,
    progress: Number.isFinite(progress) ? Math.min(100, Math.max(0, progress)) : null,
    downloaded_bytes: processed_bytes ?? null,
    total_bytes: total_bytes ?? null,
    speed_bps: phase === 'recovering' ? job.speed_bps : 0,
  }
}

const phases = {
  preparing: 'preparing',
  searching: 'searching',
  retrying_release: 'retryingRelease',
  importing: 'importing',
}

const pendingIssues = {
  HTTPStatusError: 'unconfirmed',
  ReadTimeout: 'unconfirmed',
  ConnectTimeout: 'unconfirmed',
  PoolTimeout: 'unconfirmed',
  ConnectError: 'unconfirmed',
  'VPN offline': 'vpn',
  'Indexer timeout': 'timeout',
  'Indexer connection failed': 'connection',
  'Indexer response incomplete': 'incomplete',
  'Download URL rejected': 'url',
  'Download descriptor too large': 'size',
}

function submissionDetail(detail, t) {
  const match = /^(Indexer|Downloader) HTTP ([3-5]\d{2})$/.exec(detail)
  if (match) {
    const [, service, code] = match
    if (service === 'Indexer' && ['401', '403'].includes(code))
      return t('adminDownloads.submission.denied', { code })
    const key = service === 'Downloader' ? 'downloader' : 'indexer'
    return t('adminDownloads.submission.' + key, { code })
  }
  const key = Object.hasOwn(pendingIssues, detail) ? pendingIssues[detail] : 'unconfirmed'
  return t('adminDownloads.submission.' + key)
}

export function downloadDetail(row, t) {
  if (row.phase) return ''
  const state = normalize(row.status)
  if (state === 'completed' && row.downloader_result === 'completed')
    return t('adminDownloads.transferOnly')
  if (state === 'failed' && row.downloader_result === 'missing_segments')
    return t('adminDownloads.missingSegments')
  if (state === 'pending' && (row.status_detail || row.error_reason)) {
    return submissionDetail(row.status_detail || row.error_reason, t)
  }
  if (state === 'failed' && row.retry_action === 'audio_review') {
    return t('adminDownloads.trackMismatch')
  }
  if (state === 'failed' || state === 'cancelled')
    return row.error_reason || row.status_detail || ''
  // Some clients keep the last importing phase even after a successful import.
  if (['completed', 'imported', 'inactive', 'paused'].includes(state)) return ''
  const phase = phases[normalize(row.status_phase || state)]
  return row.status_detail || (phase ? t('adminDownloads.statusDetails.' + phase) : '')
}

export function downloadEta(job) {
  if (job.phase) return null
  const { total_bytes: total, speed_bps: speed, downloaded_bytes: done } = job
  if (!['downloading', 'in_progress'].includes(normalize(job.status))) return null
  if (!(speed > 0 && total > 0 && Number.isFinite(done) && done >= 0 && done < total)) return null
  return Math.ceil((total - done) / speed)
}
