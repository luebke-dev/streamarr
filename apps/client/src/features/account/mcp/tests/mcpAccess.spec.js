import { mount, flushPromises } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import UserMcpAccess from '../UserMcpAccess.vue'

const svc = vi.hoisted(() => ({
  getMcpAccess: vi.fn(),
  createMcpKey: vi.fn(),
  revokeMcpKey: vi.fn(),
}))
vi.mock('../mcpService', () => svc)
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
vi.mock('quasar', async (importOriginal) => ({
  ...(await importOriginal()),
  useQuasar: () => ({ dialog: () => ({ onOk: (cb) => cb() }) }),
}))

it('issues a key for the selected user, hides the secret and revokes it', async () => {
  svc.getMcpAccess.mockResolvedValue({ enabled: true, endpoint: 'https://test/api/mcp', keys: [] })
  svc.createMcpKey.mockResolvedValue({
    key: 'pmcp_only_once',
    guid: 'new',
    key_prefix: 'pmcp_only',
    name: 'Client',
  })
  const wrapper = mount(UserMcpAccess, {
    props: { userGuid: 'chosen' },
    global: { stubs: { QExpansionItem: { template: '<div><slot /></div>' } } },
  })
  const vm = wrapper.vm
  await vm.load()
  vm.name = 'Client'
  await vm.issue()
  expect(svc.createMcpKey).toHaveBeenCalledWith('chosen', 'Client', [])
  expect(vm.secret).toBe('pmcp_only_once')
  expect(vm.access.keys[0]).not.toHaveProperty('key')
  vm.revoke(vm.access.keys[0])
  await flushPromises()
  expect(svc.revokeMcpKey).toHaveBeenCalledWith('new', 'chosen')
  expect(vm.secret).toBe('')
  expect(vm.access.keys).toHaveLength(0)
  wrapper.unmount()
})

it('loads the signed-in account on mount and never issues a key while disabled', async () => {
  svc.getMcpAccess.mockResolvedValue({
    enabled: false,
    endpoint: 'https://test/api/mcp',
    keys: [],
  })
  svc.createMcpKey.mockClear()
  const wrapper = mount(UserMcpAccess, {
    global: { stubs: { QExpansionItem: { template: '<div><slot /></div>' } } },
  })
  await flushPromises()
  expect(svc.getMcpAccess).toHaveBeenLastCalledWith(null)
  expect(wrapper.text()).toContain('mcp.blocked')
  wrapper.vm.name = 'Second client'
  await wrapper.vm.issue()
  expect(svc.createMcpKey).not.toHaveBeenCalled()
  wrapper.unmount()
})
