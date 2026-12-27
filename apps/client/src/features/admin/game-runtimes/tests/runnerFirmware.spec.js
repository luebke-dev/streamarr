import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import RunnerFirmware from '../RunnerFirmware.vue'

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))
const dialog = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ dialog, notify }),
}))

const group = { requirement: 'required', paths: ['pcsx2/bios/*.bin'], present: [], invalid: [] }
function render() {
  const options = { global: { stubs: { QDialog: true, QBtn: true } } }
  return mount(RunnerFirmware, options)
}

beforeEach(() => {
  vi.clearAllMocks()
  api.get.mockResolvedValue({
    data: [
      {
        title: 'PSX',
        missing: false,
        platform: 'psx',
        core: 'pcsx_rearmed',
        groups: [{ ...group, requirement: 'optional' }],
      },
      { title: 'PlayStation 2', missing: true, platform: 'ps2', core: 'pcsx2', groups: [group] },
      {
        title: 'Channel F',
        missing: true,
        platform: 'channel_f',
        core: 'freechaf',
        groups: [group, group],
      },
    ],
  })
})
it('counts systems, separates optional firmware and finds cores', async () => {
  const view = render()
  await flushPromises()
  expect(view.vm.missing).toBe(2)
  view.vm.query = 'pcsx_rearmed'
  expect(view.vm.filtered.map((row) => row.platform)).toEqual(['psx'])
  expect(view.vm.filtered[0].missing).toBe(false)
  view.unmount()
})

it('sends binary content and requires confirmation for a single revision', async () => {
  const onOk = vi.fn()
  dialog.mockReturnValue({ onOk })
  const view = render()
  await flushPromises()
  const file = new File(['test'], 'console.bin')
  api.put.mockRejectedValueOnce({
    response: { status: 409, data: { detail: { revision: 'current' } } },
  })
  await view.vm.send('ps2', 'pcsx2/bios/console.bin', file)
  expect(api.put).toHaveBeenCalledTimes(1)
  expect(api.put).toHaveBeenCalledWith(
    '/api/game-runtimes/firmware/ps2',
    file,
    expect.objectContaining({
      params: { path: 'pcsx2/bios/console.bin' },
      headers: { 'Content-Type': 'application/octet-stream' },
    }),
  )
  expect(onOk).toHaveBeenCalledTimes(1)
  api.put.mockResolvedValueOnce({ status: 204 })
  await onOk.mock.calls[0][0]()
  expect(api.put.mock.calls[1][2].headers['If-Match']).toBe('current')
  expect(api.get).toHaveBeenCalledTimes(2)
  view.unmount()
})
