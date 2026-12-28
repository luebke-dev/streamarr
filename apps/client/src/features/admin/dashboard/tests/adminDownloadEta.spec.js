import { expect, it } from 'vitest'
import { downloadDetail, downloadEta } from 'src/features/admin/dashboard/downloadStatus'
const active = { status: 'Downloading', total_bytes: 100, downloaded_bytes: 25, speed_bps: 10 }
it('estimates remaining transfer time in seconds', () => {
  expect(downloadEta(active)).toBe(8)
})
it('explains why an audio import is waiting for review', () => {
  const row = {
    status: 'Failed',
    retry_action: 'audio_review',
    error_reason: 'English raw message',
  }
  expect(downloadDetail(row, (key) => key)).toBe('adminDownloads.trackMismatch')
})

it('hides misleading estimates', () => {
  for (const change of [
    { speed_bps: 0 },
    { downloaded_bytes: null },
    { downloaded_bytes: 100 },
    { status: 'paused' },
    { status: 'failed' },
  ]) {
    expect(downloadEta({ ...active, ...change })).toBeNull()
  }
})
