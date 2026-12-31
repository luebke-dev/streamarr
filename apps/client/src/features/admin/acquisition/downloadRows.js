import { downloadEta, presentDownload } from '../dashboard/downloadStatus'

export const downloadGroups = ['active', 'queued', 'paused', 'completed', 'failed']

function groupFor(status) {
  switch (status) {
    case 'downloading':
    case 'in_progress':
    case 'importing':
    case 'preparing':
    case 'searching':
    case 'retrying_release':
      return 'active'
    case 'queued':
    case 'pending':
      return 'queued'
    case 'paused':
      return 'paused'
    case 'completed':
    case 'imported':
      return 'completed'
    case 'failed':
    case 'cancelled':
      return 'failed'
    default:
      return 'other'
  }
}

function jobKey(client, id, title) {
  // A local ID is unique within one downloader only. Never fall back to
  // a similarly named job if the row already has an external ID.
  return JSON.stringify([client, id ? String(id) : null, id ? null : title])
}

function liveKey(job) {
  return jobKey(job.downloader_guid ?? job.downloader, job.id, job.name)
}

export function queueChanged(previous, next) {
  if (!previous || previous.length !== next.length) return true
  const keys = new Set(previous.map(liveKey))
  return next.some((job) => !keys.has(liveKey(job)))
}

function canRefresh(status) {
  return ['queued', 'paused', 'active'].includes(groupFor(status)) && status !== 'importing'
}

export function downloadRows(downloads, jobs) {
  const active = new Map()
  for (const job of jobs) {
    if (job.id) active.set(liveKey(job), job)
    if (job.name) active.set(jobKey(job.downloader_guid ?? job.downloader, null, job.name), job)
  }
  return downloads.map((row) => {
    const saved = row.status.toLowerCase()
    const live = canRefresh(saved)
      ? active.get(jobKey(row.downloader_guid ?? row.downloader_name, row.external_id, row.title))
      : null
    const status = live?.status?.toLowerCase() || saved
    const group = groupFor(status)
    const progress = Math.max(0, Math.min(100, live?.progress ?? row.progress ?? 0))
    const total = live?.total_bytes || row.size_bytes || null
    const job = presentDownload({
      ...row,
      ...(live && saved === 'pending' && status !== 'pending'
        ? { status_detail: null, error_reason: null }
        : {}),
      status,
      can_retry_submission: !live && status === 'pending' && row.can_retry_submission === true,
      paused_by_queue: live?.paused_by_queue === true,
      group,
      label: row.display_title || row.title,
      searchTerms: [row.title, row.downloader_name, row.started_by_name, row.show_title].join(' '),
      progress,
      total_bytes: total,
      downloaded_bytes: live?.downloaded_bytes ?? (total && Math.round((total * progress) / 100)),
      speed_bps: group === 'active' ? (live?.speed_bps ?? 0) : 0,
      processing: live?.processing,
    })
    job.eta_seconds = downloadEta(job)
    // Keep active transfers at the top, closest to completion first.
    const rank = downloadGroups.indexOf(group)
    job.rank = (rank < 0 ? downloadGroups.length : rank) * 101 - (group === 'active' ? progress : 0)
    return job
  })
}
