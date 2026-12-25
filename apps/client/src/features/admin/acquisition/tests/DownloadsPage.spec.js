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
  deleteDownload: vi.fn(),
}))
vi.mock('../acquisitionAdminService', () => svc)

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
