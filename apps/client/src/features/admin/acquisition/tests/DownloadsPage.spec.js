import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import DownloadsPage from '../DownloadsPage.vue'
import { downloadRows } from '../downloadRows'

const svc = vi.hoisted(() => ({
  listDownloads: vi.fn(),
  getDownloadOverview: vi.fn(),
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
  return { id, downloader, progress, status: 'downloading', speed_bps: 1024, total_bytes: 102400 }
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
  svc.listDownloads.mockResolvedValue(history)
  svc.getDownloadOverview.mockResolvedValue(overview)
})
afterEach(() => {
  page?.unmount()
  page = null
  vi.useRealTimers()
})

it('matches only the right job in each service and never reopens settled entries', () => {
  const rows = downloadRows(
    [
      row('1', 'Downloading'),
      row('2', 'Queued', { external_id: '1', downloader_name: 'Torrent' }),
      row('3', 'Imported', { external_id: '1' }),
      row('4', 'Downloading', { external_id: null }),
      row('5', 'Queued', { title: 'Release 4' }),
    ],
    [live('1', 11), live('1', 15, 'Torrent'), { ...live('7', 20), name: 'Release 4' }],
  )
  expect(rows.map((item) => item.progress)).toEqual([11, 15, 0, 20, 0])
  expect(rows[0].eta_seconds).toBe(89)
  expect(rows[2].status).toBe('imported')
})

it('keeps distinct downloader IDs apart even with identical labels and local job IDs', () => {
  const transfers = ['first', 'second'].map((downloader_guid) =>
    row('same', 'Downloading', { downloader_guid }),
  )
  const jobs = [
    { ...live('same', 8), downloader_guid: 'first' },
    { ...live('same', 25), downloader_guid: 'second' },
  ]
  expect(downloadRows(transfers, jobs).map((job) => job.progress)).toEqual([8, 25])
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
  expect(page.findAll('.service-entry')).toHaveLength(1)
  await page.get('.service-entry button').trigger('click')
  await flushPromises()
  expect(svc.setDownloadPaused).toHaveBeenLastCalledWith('5', false)
})

it('limits removal to the originally confirmed failures still in failed state', async () => {
  vi.useFakeTimers()
  await render()
  await page.findAll('.filters button')[5].trigger('click')
  expect(page.text()).toContain('Disk full')
  expect(page.findAll('.service-entry')).toHaveLength(2)
  await page.get('.clear-failed').trigger('click')
  svc.listDownloads.mockResolvedValue([
    row('3', 'Queued'),
    row('4', 'Cancelled'),
    row('7', 'Failed'),
  ])
  await vi.advanceTimersByTimeAsync(31000)
  await flushPromises()
  await page.findAll('.dialog button').at(-1).trigger('click')
  await flushPromises()
  expect(svc.deleteDownload).toHaveBeenCalledExactlyOnceWith('4')
})

it('reports partial queue failures, keeps the history during outages and recovers', async () => {
  vi.useFakeTimers()
  svc.pauseDownloadQueue.mockResolvedValue({ downloaders: [{ ok: true }, { ok: false }] })
  await render()
  await page.get('.overview button').trigger('click')
  await flushPromises()
  expect(page.text()).toContain(de.adminDownloads.queue.partial)
  svc.getDownloadOverview.mockRejectedValueOnce(new Error())
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.text()).toContain(de.adminDownloads.loadError)
  expect(page.text()).toContain('Film 1')
  expect(page.find('.overview').exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(5000)
  expect(page.text()).not.toContain(de.adminDownloads.loadError)
  expect(page.find('.overview').exists()).toBe(true)
})

it('separates extraction progress from the overlapping transfer and ignores stale ETA', async () => {
  svc.getDownloadOverview.mockResolvedValue({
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
  svc.listDownloads.mockResolvedValue([row('1', 'Downloading'), row('2', 'Downloading')])
  svc.getDownloadOverview.mockResolvedValue({ ...overview, jobs: [extracting, live('2', 31)] })
  await render()
  expect(page.text()).toContain('Entpacken')
  svc.getDownloadOverview.mockResolvedValue({ ...overview, jobs: [live('2', 43), extracting] })
  await vi.advanceTimersByTimeAsync(5000)
  expect(svc.listDownloads).toHaveBeenCalledTimes(1)
  svc.getDownloadOverview.mockResolvedValue({ ...overview, jobs: [live('2', 52), live('3', 1)] })
  svc.listDownloads.mockResolvedValue([
    row('1', 'Imported'),
    row('2', 'Downloading'),
    row('3', 'Downloading'),
  ])
  await vi.advanceTimersByTimeAsync(5000)
  expect(svc.listDownloads).toHaveBeenCalledTimes(2)
  expect(page.text()).toContain('Film 3')
  expect(page.text()).not.toContain('Entpacken')
  expect(page.text()).not.toContain('92 %')
})

it('shows real verification and repair values or an indeterminate bar when unavailable', async () => {
  vi.useFakeTimers()
  const show = (phase, progress) =>
    svc.getDownloadOverview.mockResolvedValue({
      ...overview,
      speed_bps: 0,
      counts: { downloading: 1 },
      jobs: [{ ...live('1', 92.15), processing: { phase, progress } }],
    })
  svc.listDownloads.mockResolvedValue([row('1', 'Downloading', { status_detail: 'stale' })])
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
  svc.listDownloads.mockResolvedValue([torrent('1'), torrent('2')])
  svc.getDownloadOverview.mockResolvedValue({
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
  svc.listDownloads.mockResolvedValue([
    row('1', 'pending', denied),
    row('3', 'pending', denied),
    row('4', 'pending', { error_reason: 'Indexer HTTP 429' }),
  ])
  await render()
  const retry = '[aria-label^="Nach Freigabe erneut versuchen"]'
  expect(page.findAll(retry)).toHaveLength(1)
  expect(page.text()).toContain('Indexer-Zugriff verweigert (HTTP 403)')
  expect(svc.retrySubmission).not.toHaveBeenCalled()
  svc.listDownloads.mockResolvedValue([row('3', 'queued')])
  await page.get(retry).trigger('click')
  await flushPromises()
  expect(svc.retrySubmission).toHaveBeenCalledExactlyOnceWith('3')
  expect(svc.setDownloadPaused).not.toHaveBeenCalled()
  expect(page.find(retry).exists()).toBe(false)
})

it('retains the denial and never retries on a timer after another refusal', async () => {
  svc.listDownloads.mockResolvedValue([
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
  svc.listDownloads.mockResolvedValue([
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
  svc.getDownloadOverview.mockResolvedValue({ ...overview, jobs: [] })
  svc.listDownloads.mockResolvedValue([row('1', 'Paused')])
  svc.setDownloadPaused.mockRejectedValueOnce({
    response: { status: 409, data: { detail: { code: 'download_finished', status: 'completed' } } },
  })
  await render()
  svc.listDownloads.mockResolvedValue([row('1', 'Completed', { downloader_result: 'completed' })])
  await page.get('[aria-label="Fortsetzen · Film 1"]').trigger('click')
  await flushPromises()
  expect(page.text()).toContain('Dieser Download ist bereits beendet.')
  expect(page.text()).toContain('Import nicht bestätigt.')
  expect(page.text()).not.toContain('freien Speicher')
  expect(page.find('[aria-label="Fortsetzen · Film 1"]').exists()).toBe(false)
  expect(svc.setDownloadPaused).toHaveBeenCalledExactlyOnceWith('1', false)
})
