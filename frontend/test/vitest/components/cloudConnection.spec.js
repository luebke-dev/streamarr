import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import CloudConnection from 'src/components/admin/CloudConnection.vue'

const svc = vi.hoisted(() => ({ cloudConnection: vi.fn(), cloudUsage: vi.fn() }))
vi.mock('src/services/gameRuntimesService', () => svc)
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ dialog: () => ({ onOk: (cb) => cb() }) }),
}))

it('requires confirmation before linking, shows usage and clears it on disconnect', async () => {
  svc.cloudConnection
    .mockResolvedValueOnce({
      configured: true,
      approval: 'proof',
      url: 'https://cloud.example.org/connect',
      fingerprint: 'key',
    })
    .mockResolvedValueOnce({ configured: true, connected: true, relay: false, fingerprint: 'key' })
    .mockResolvedValueOnce({ configured: true, connected: false })
  svc.cloudUsage.mockResolvedValue({
    collecting: false,
    months: [{ month: '2026-12', bytes: 4096, updated: 1 }],
  })
  const wrapper = mount(CloudConnection)
  await flushPromises()
  expect(svc.cloudUsage).not.toHaveBeenCalled()
  await wrapper.vm.load('activate')
  expect(svc.cloudConnection).toHaveBeenLastCalledWith({ action: 'activate', approval: 'proof' })
  expect(wrapper.text()).toContain('2026-12')
  expect(wrapper.text()).toContain('cloud.stale')
  wrapper.vm.unlink()
  await flushPromises()
  expect(wrapper.vm.usage).toBeNull()
  wrapper.unmount()
})
