import { expect, it } from 'vitest'
import { downloadEta } from 'src/features/admin/dashboard/downloadStatus'
const active = { status: 'Downloading', total_bytes: 100, downloaded_bytes: 25, speed_bps: 10 }
it('estimates remaining transfer time in seconds', () => {
  expect(downloadEta(active)).toBe(8)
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
