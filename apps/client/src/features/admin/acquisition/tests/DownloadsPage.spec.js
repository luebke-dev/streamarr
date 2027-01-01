import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import DownloadsPage from '../DownloadsPage.vue'
import { downloadGroups, downloadRows } from '../downloadRows'

const svc = vi.hoisted(() => ({
  getDownloadPage: vi.fn(),
  pauseDownloadQueue: vi.fn(),
  resumeDownloadQueue: vi.fn(),
  setDownloadPaused: vi.fn(),
  retrySubmission: vi.fn(),
  deleteDownload: vi.fn(),
}))
vi.mock('../acquisitionAdminService', () => svc)
vi.mock('src/features/admin/installations/installationService', () => ({
  listBuilds: vi.fn(async () => ({ items: [], more: false })),
}))

const savedRows = vi.fn()
const liveQueue = vi.fn()

function row(guid, status, extra = {}) {
  return {
    guid,
    title: 'Release ' + guid,
    display_title: 'Film ' + guid,
    downloader_name: 'Usenet',
    external_id: guid,
    status,
    ...extra,
  }
}
function live(id, progress, downloader = 'Usenet') {
  return {
    id,
    downloader,
    downloader_guid: downloader,
    progress,
    status: 'downloading',
    speed_bps: 1024,
    total_bytes: 102400,
  }
}
const overview = {
  paused: false,
  speed_bps: 2048,
  downloaders: [{ label: 'Usenet', reachable: true }],
  jobs: [live('1', 42), live('2', 75)],
}
const history = [
  row('1', 'Queued'),
  row('2', 'Downloading'),
  row('3', 'Failed', { error_reason: 'Disk full' }),
  row('4', 'Cancelled'),
  row('5', 'Paused'),
  row('6', 'Imported', { status_phase: 'importing' }),
]
let page
async function render() {
  page = mount(DownloadsPage, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        RouterLink: RouterLinkStub,
        QDialog: {
          props: ['modelValue'],
          template: '<div v-if="modelValue" class="dialog"><slot /></div>',
        },
      },
    },
  })
  await flushPromises()
}
beforeEach(() => {
  vi.resetAllMocks()
  savedRows.mockResolvedValue(history)
  liveQueue.mockResolvedValue(overview)
  svc.getDownloadPage.mockImplementation(
    async ({ group, search, page, per_page, known_revision }) => {
      const { jobs, ...active } = await liveQueue()
      const running = jobs.filter((j) => j.status === 'downloading')
      active.revision = jobs
        .map((j) => [j.downloader_guid, j.id, j.status].join('/'))
        .sort()
        .join(',')
      active.processing_only =
        running.length > 0 &&
        running.every((j) => j.processing && j.processing.phase !== 'recovering')
      if (known_revision && known_revision === active.revision)
        return { overview: active, updates: running }
      const saved = await savedRows()
      const states = {
        queued: 'queued',
        pending: 'queued',
        downloading: 'active',
        paused: 'paused',
        imported: 'completed',
        completed: 'completed',
        cancelled: 'failed',
        failed: 'failed',
      }
      const all = saved.map((r) => {
        const settled = ['Imported', 'Completed', 'Failed', 'Cancelled'].includes(r.status)
        const live =
          (!settled &&
            jobs.find((j) => j.downloader === r.downloader_name && j.id === r.external_id)) ||
          null
        return { ...r, live, group: states[(live?.status || r.status).toLowerCase()] }
      })
      const groups = { all: all.length }
      for (const row of all) groups[row.group] = (groups[row.group] || 0) + 1
      const rank = (r) =>
        downloadGroups.indexOf(r.group) * 101 - (r.group === 'active' ? r.live?.progress || 0 : 0)
      const matching = all
        .filter((r) => group === 'all' || group === r.group)
        .filter((r) => !search || r.display_title.includes(search))
        .sort((a, b) => rank(a) - rank(b))
      const items = matching.slice((page - 1) * per_page, page * per_page)
      return { items, groups, total: matching.length, overview: active }
    },
  )
})
afterEach(() => {
  page?.unmount()
  page = null
  vi.useRealTimers()
})

it('applies progress to the matching service and never reopens settled entries', () => {
  const rows = downloadRows(
    [
      row('1', 'Downloading', { group: 'active', live: live('1', 4) }),
      row('2', 'Downloading', { group: 'active', live: live('1', 7, 'Torrent') }),
      row('3', 'Imported', { group: 'completed', external_id: '1', live: null }),
      row('4', 'Paused', { group: 'paused', live: { ...live('7', 20), status: 'paused' } }),
    ],
    [live('1', 11), live('1', 15, 'Torrent')],
  )
  expect(rows.map((item) => item.progress)).toEqual([11, 15, 0, 20])
  expect(rows[0].eta_seconds).toBe(89)
  expect(rows[2].status).toBe('imported')
})

it('uses the shared cards, offers individual actions and shows the most advanced transfer first', async () => {
  await render()
  expect(page.find('table').exists()).toBe(false)
  expect(page.find('input[type="number"]').exists()).toBe(false)
  const cards = page.findAll('.service-entry')
  expect(cards).toHaveLength(6)
  expect(cards[0].text()).toContain('Film 2')
  expect(cards[0].text()).toContain('75 %')
  expect(cards[0].text()).toContain('0:25')
  expect(page.text()).not.toContain('Importiere in die Bibliothek')
  await cards[0].get('button').trigger('click')
  await flushPromises()
  expect(svc.setDownloadPaused).toHaveBeenCalledWith('2', true)
  await page.findAll('.filters button')[3].trigger('click')
  await flushPromises()
  expect(page.findAll('.service-entry')).toHaveLength(1)
  await page.get('.service-entry button').trigger('click')
  await flushPromises()
  expect(svc.setDownloadPaused).toHaveBeenLastCalledWith('5', false)
})

it('limits removal to the originally confirmed failures still in failed state', async () => {
  vi.useFakeTimers()
  await render()
  await page.findAll('.filters button')[5].trigger('click')
  await flushPromises()
  expect(page.text()).toContain('Disk full')
  expect(page.findAll('.service-entry')).toHaveLength(2)
  await page.get('.clear-failed').trigger('click')
  await flushPromises()
  savedRows.mockResolvedValue([row('3', 'Queued'), row('4', 'Cancelled'), row('7', 'Failed')])
  await vi.advanceTimersByTimeAsync(31000)
  await flushPromises()
  await page.findAll('.dialog button').at(-1).trigger('click')
  await flushPromises()
  expect(svc.deleteDownload).toHaveBeenCalledExactlyOnceWith('4')
})

it('never replaces a single delete dialog with a late selection of all failures', async () => {
  await render()
  await page.findAll('.filters button')[5].trigger('click')
  await flushPromises()
  const pending = Promise.withResolvers()
  svc.getDownloadPage.mockReturnValueOnce(pending.promise)
  await page.get('.clear-failed').trigger('click')
  await page.get('[aria-label="Löschen · Film 3"]').trigger('click')
  pending.resolve({ items: [row('3', 'Failed'), row('4', 'Cancelled')], total: 2 })
  await flushPromises()
  expect(page.get('.dialog').text()).toContain('Film 3')
  await page.findAll('.dialog button').at(-1).trigger('click')
  await flushPromises()
  expect(svc.deleteDownload).toHaveBeenCalledExactlyOnceWith('3')
})

it('cancels the failed selection even if the same tab reopens before the first page arrives', async () => {
  await render()
  const filters = page.findAll('.filters button')
  await filters[5].trigger('click')
  await flushPromises()
  const pending = Promise.withResolvers()
  svc.getDownloadPage.mockReturnValueOnce(pending.promise)
  await page.get('.clear-failed').trigger('click')
  const [, signal] = svc.getDownloadPage.mock.lastCall
  await filters[0].trigger('click')
  await flushPromises()
  await filters[5].trigger('click')
  pending.resolve({ items: [row('3', 'Failed')], total: 101 })
  await flushPromises()
  expect(page.find('.dialog').exists()).toBe(false)
  expect(signal.aborted).toBe(true)
  expect(svc.getDownloadPage.mock.lastCall[0].page).toBe(1)
})

it('reports partial queue failures, keeps the history during outages and recovers', async () => {
  vi.useFakeTimers()
  svc.pauseDownloadQueue.mockResolvedValue({ downloaders: [{ ok: true }, { ok: false }] })
  await render()
  await page.get('.overview button').trigger('click')
  await flushPromises()
  expect(page.text()).toContain(de.adminDownloads.queue.partial)
  liveQueue.mockRejectedValueOnce(new Error())
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.text()).toContain(de.adminDownloads.loadError)
  expect(page.text()).toContain('Film 1')
  expect(page.find('.overview').exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.text()).not.toContain(de.adminDownloads.loadError)
  expect(page.find('.overview').exists()).toBe(true)
})

it('separates extraction progress from the overlapping transfer and ignores stale ETA', async () => {
  liveQueue.mockResolvedValue({
    ...overview,
    jobs: [
      {
        ...live('1', 92.15),
        processing: { phase: 'extracting', progress: 50, processed_bytes: 4096, total_bytes: 8192 },
      },
      live('2', 25),
    ],
  })
  await render()
  const [unpack, transfer] = page.findAll('.service-entry')
  expect(unpack.text()).toContain('Entpacken')
  expect(unpack.text()).toContain('50 %')
  expect(unpack.text()).not.toContain('92 %')
  expect(unpack.find('.live').exists()).toBe(false)
  expect(unpack.find('.progress-data span').text()).toMatch(/4 KB\s*\/\s*8 KB/)
  expect(transfer.text()).toContain('25 %')
  expect(transfer.find('.live').exists()).toBe(true)
  expect(unpack.findAll('button')).toHaveLength(2)
})

it('refreshes history on a job switch without refetching for progress or order changes', async () => {
  vi.useFakeTimers()
  const extracting = {
    ...live('1', 92.15),
    processing: { phase: 'extracting', progress: 93 },
  }
  savedRows.mockResolvedValue([row('1', 'Downloading'), row('2', 'Downloading')])
  liveQueue.mockResolvedValue({ ...overview, jobs: [extracting, live('2', 31)] })
  await render()
  expect(page.text()).toContain('Entpacken')
  liveQueue.mockResolvedValue({ ...overview, jobs: [live('2', 43), extracting] })
  await vi.advanceTimersByTimeAsync(5000)
  expect(savedRows).toHaveBeenCalledTimes(1)
  liveQueue.mockResolvedValue({ ...overview, jobs: [live('2', 52), live('3', 1)] })
  savedRows.mockResolvedValue([
    row('1', 'Imported'),
    row('2', 'Downloading'),
    row('3', 'Downloading'),
  ])
  await vi.advanceTimersByTimeAsync(5000)
  expect(savedRows).toHaveBeenCalledTimes(2)
  expect(page.text()).toContain('Film 3')
  expect(page.text()).not.toContain('Entpacken')
  expect(page.text()).not.toContain('92 %')
})

it('shows real verification and repair values or an indeterminate bar when unavailable', async () => {
  vi.useFakeTimers()
  const show = (phase, progress) =>
    liveQueue.mockResolvedValue({
      ...overview,
      speed_bps: 0,
      counts: { downloading: 1 },
      jobs: [{ ...live('1', 92.15), processing: { phase, progress } }],
    })
  savedRows.mockResolvedValue([row('1', 'Downloading', { status_detail: 'stale' })])
  show('verifying', null)
  await render()
  expect(page.text()).toContain('Prüfen')
  expect(page.text()).toContain('Verarbeitung')
  expect(page.text()).not.toContain('0 B/s')
  expect(page.text()).not.toContain('stale')
  expect(page.find('.progress-data').exists()).toBe(false)
  show('verifying', 40)
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.text()).toContain('40 %')
  expect(page.text()).not.toContain('0 B/s')
  show('repairing', 61.5)
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.text()).toContain('Reparieren')
  expect(page.text()).toContain('61 %')
  show('finalizing', null)
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.text()).toContain('Abschließen')
  expect(page.find('.progress-data').exists()).toBe(false)
})

it('resumes only a manually paused torrent, leaving the global pause to the queue controls', async () => {
  const torrent = (id) => row(id, 'Downloading', { downloader_name: 'Torrent' })
  savedRows.mockResolvedValue([torrent('1'), torrent('2')])
  liveQueue.mockResolvedValue({
    ...overview,
    paused: true,
    jobs: [
      { ...live('1', 42, 'Torrent'), status: 'paused', paused_by_queue: true },
      { ...live('2', 75, 'Torrent'), status: 'paused' },
    ],
  })
  await render()
  expect(page.text()).toContain('42 %')
  expect(page.find('[aria-label="Fortsetzen · Film 1"]').exists()).toBe(false)
  await page.get('[aria-label="Fortsetzen · Film 2"]').trigger('click')
  await flushPromises()
  expect(svc.setDownloadPaused).toHaveBeenCalledWith('2', false)
  expect(svc.resumeDownloadQueue).not.toHaveBeenCalled()
})

it('retries one refused job only on request, and hides the action on live jobs', async () => {
  const denied = { status_detail: 'Indexer HTTP 403', can_retry_submission: true }
  savedRows.mockResolvedValue([
    row('1', 'pending', denied),
    row('3', 'pending', denied),
    row('4', 'pending', { error_reason: 'Indexer HTTP 429' }),
  ])
  await render()
  const retry = '[aria-label^="Nach Freigabe erneut versuchen"]'
  expect(page.findAll(retry)).toHaveLength(1)
  expect(page.text()).toContain('Indexer-Zugriff verweigert (HTTP 403)')
  expect(svc.retrySubmission).not.toHaveBeenCalled()
  savedRows.mockResolvedValue([row('3', 'queued')])
  await page.get(retry).trigger('click')
  await flushPromises()
  expect(svc.retrySubmission).toHaveBeenCalledExactlyOnceWith('3')
  expect(svc.setDownloadPaused).not.toHaveBeenCalled()
  expect(page.find(retry).exists()).toBe(false)
})

it('retains the denial and never retries on a timer after another refusal', async () => {
  savedRows.mockResolvedValue([
    row('3', 'pending', { can_retry_submission: true, error_reason: 'Indexer HTTP 401' }),
  ])
  svc.retrySubmission.mockRejectedValue({ response: { status: 409 } })
  vi.useFakeTimers()
  await render()
  await page.get('[aria-label^="Nach Freigabe erneut versuchen"]').trigger('click')
  await flushPromises()
  expect(page.text()).toContain('Indexer-Zugang')
  await vi.advanceTimersByTimeAsync(35000)
  expect(svc.retrySubmission).toHaveBeenCalledTimes(1)
})

it('separates a finished transfer from an import and hides controls on terminal results', async () => {
  savedRows.mockResolvedValue([
    row('1', 'Completed', { downloader_result: 'completed', progress: 100 }),
    row('2', 'Failed', { downloader_result: 'missing_segments' }),
    row('3', 'Imported'),
  ])
  await render()
  expect(page.text()).toContain('Download fertig. Import nicht bestätigt.')
  expect(page.text()).toContain('Im Usenet fehlen Teile dieses Releases.')
  expect(page.text()).toContain('Importiert')
  expect(page.find('[aria-label^="Pausieren · Film"]').exists()).toBe(false)
  expect(page.find('[aria-label^="Fortsetzen · Film"]').exists()).toBe(false)
  expect(svc.setDownloadPaused).not.toHaveBeenCalled()
})

it('refreshes a finished transfer on a stale click without reporting a storage failure', async () => {
  liveQueue.mockResolvedValue({ ...overview, jobs: [] })
  savedRows.mockResolvedValue([row('1', 'Paused')])
  svc.setDownloadPaused.mockRejectedValueOnce({
    response: { status: 409, data: { detail: { code: 'download_finished', status: 'completed' } } },
  })
  await render()
  savedRows.mockResolvedValue([row('1', 'Completed', { downloader_result: 'completed' })])
  await page.get('[aria-label="Fortsetzen · Film 1"]').trigger('click')
  await flushPromises()
  expect(page.text()).toContain('Dieser Download ist bereits beendet.')
  expect(page.text()).toContain('Import nicht bestätigt.')
  expect(page.text()).not.toContain('freien Speicher')
  expect(page.find('[aria-label="Fortsetzen · Film 1"]').exists()).toBe(false)
  expect(svc.setDownloadPaused).toHaveBeenCalledExactlyOnceWith('1', false)
})

it('pages the history, uses server counts and resets the range on a new filter', async () => {
  savedRows.mockResolvedValue(
    Array.from({ length: 55 }, (_, i) => row(String(100 + i), i === 54 ? 'Failed' : 'Imported')),
  )
  await render()
  expect(svc.getDownloadPage).toHaveBeenCalledWith(
    { group: 'all', order_by: 'rank', order_desc: false, page: 1, per_page: 24 },
    expect.any(AbortSignal),
  )
  expect(page.findAll('.service-entry')).toHaveLength(24)
  expect(page.findAll('.filters .count').map((t) => t.text())).toEqual([
    '55',
    '0',
    '0',
    '0',
    '54',
    '1',
  ])
  page.getComponent({ name: 'PageEndTrigger' }).vm.$emit('load')
  await flushPromises()
  expect(page.findAll('.service-entry')).toHaveLength(48)
  expect(svc.getDownloadPage.mock.lastCall[0].page).toBe(2)
  await page.findAll('.filters button')[5].trigger('click')
  await flushPromises()
  expect(svc.getDownloadPage.mock.lastCall[0]).toMatchObject({ page: 1, group: 'failed' })
  expect(page.findAll('.service-entry')).toHaveLength(1)
  expect(page.text()).toContain('Film 154')
})

it('reloads counters when a transfer changes state without changing ID', async () => {
  vi.useFakeTimers()
  await render()
  liveQueue.mockResolvedValue({
    ...overview,
    jobs: [{ ...live('1', 42), status: 'paused' }, live('2', 75)],
  })
  await vi.advanceTimersByTimeAsync(5000)
  expect(svc.getDownloadPage).toHaveBeenCalledTimes(2)
  expect(page.findAll('.filters .count').map((t) => t.text())).toEqual([
    '6',
    '1',
    '0',
    '2',
    '1',
    '2',
  ])
})
