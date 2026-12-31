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

it.each([
  ['HTTPStatusError', 'unconfirmed', null],
  ['VPN offline', 'vpn', null],
  ['Indexer HTTP 401', 'denied', '401'],
  ['Indexer HTTP 403', 'denied', '403'],
  ['Downloader HTTP 403', 'downloader', '403'],
  ['Indexer HTTP 429', 'indexer', '429'],
  ['Downloader HTTP 503', 'downloader', '503'],
  ['Indexer connection failed', 'connection', null],
  ['Indexer HTTP 403 https://example.test/secret', 'unconfirmed', null],
])('explains a pending job without rendering the raw failure %s', (detail, issue, code) => {
  const row = { status: 'pending', status_detail: detail }
  expect(downloadDetail(row, (key, values) => [key, values?.code ?? null])).toEqual([
    'adminDownloads.submission.' + issue,
    code,
  ])
})
