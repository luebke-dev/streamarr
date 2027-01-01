import { downloadEta, presentDownload } from '../dashboard/downloadStatus'

export const downloadGroups = ['active', 'queued', 'paused', 'completed', 'failed']

function liveKey(job) {
  return JSON.stringify([job.downloader_guid, job.id || job.name])
}

export function downloadRows(downloads, updates) {
  const active = new Map(updates.map((job) => [liveKey(job), job]))
  return downloads.map((row) => {
    const saved = row.status.toLowerCase()
    const live = row.live && (active.get(liveKey(row.live)) ?? row.live)
    const status = live?.status?.toLowerCase() || saved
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
      label: row.display_title || row.title,
      progress,
      total_bytes: total,
      downloaded_bytes: live?.downloaded_bytes ?? (total && Math.round((total * progress) / 100)),
      speed_bps: row.group === 'active' ? (live?.speed_bps ?? 0) : 0,
      processing: live?.processing,
    })
    job.eta_seconds = downloadEta(job)
    return job
  })
}
