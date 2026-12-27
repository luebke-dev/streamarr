import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import en from 'src/i18n/en-US'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import CreateKeyDialog from '../CreateKeyDialog.vue'
import IntegrationAccess from '../IntegrationAccess.vue'

const svc = vi.hoisted(() => ({
  getMcpAccess: vi.fn(),
  getConnections: vi.fn(),
  createApiKey: vi.fn(),
  disconnect: vi.fn(),
  createMcpKey: vi.fn(),
  revokeMcpKey: vi.fn(),
}))
vi.mock('../integrationService', () => svc)
const copy = vi.hoisted(() => vi.fn())
vi.mock('src/shared/composables/useClipboard', () => ({ useClipboard: () => ({ copy }) }))
const key = {
  guid: 'key-1',
  key_prefix: 'example',
  name: 'Client',
  mcp_permissions: ['control'],
  last_used_at: null,
}
const endpoint = 'https://example.invalid/api/mcp'
const access = () => ({
  enabled: true,
  available_permissions: ['control', 'games'],
  endpoint,
  keys: [],
})
let page

async function show(userGuid = null, data = access(), mcpEnabled = true) {
  svc.getMcpAccess.mockResolvedValue(data)
  page = mount(IntegrationAccess, {
    props: { userGuid, mcpEnabled },
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: {
        QPageSticky: { template: '<aside><slot /></aside>' },
        QMenu: { template: '<nav><slot /></nav>' },
        QDialog: {
          props: ['modelValue'],
          emits: ['hide'],
          watch: {
            modelValue(open) {
              if (!open) this.$emit('hide')
            },
          },
          template: '<div v-if="modelValue"><slot /></div>',
        },
        ConfirmDeleteDialog: true,
      },
    },
  })
  await flushPromises()
}

beforeEach(() => {
  vi.resetAllMocks()
  svc.getConnections.mockResolvedValue({
    api_endpoint: 'https://example.invalid/api',
    available_scopes: ['catalog', 'activity', 'control', 'game_status', 'game_start', 'game_end'],
    items: [],
  })
})
afterEach(() => page?.unmount())

it('keeps explanations, server address and permission controls inside the create dialog', async () => {
  await show(null, { ...access(), keys: [key] })
  expect(svc.getMcpAccess).toHaveBeenCalledWith(null)
  const card = page.getComponent(EntryCard)
  expect(card.text()).toContain(key.key_prefix)
  expect(card.text()).toContain(de.mcp.labels.control)
  expect(card.text()).toContain(de.mcp.unused)
  expect(page.text()).not.toContain(de.mcp.hint)
  expect(page.text()).not.toContain(de.mcp.permissions.control)
  expect(page.find('input').exists()).toBe(false)
  expect(page.findComponent(CreateKeyDialog).exists()).toBe(false)
  await page.get('aside .floating-add-button').trigger('click')
  expect(page.text()).toContain(de.mcp.hint)
  expect(page.text()).toContain(de.mcp.permissions.control)
  expect(page.get('input[readonly]').element.value).toBe(endpoint)
  expect(page.findAll('[role=checkbox]')).toHaveLength(2)
  expect(svc.createMcpKey).not.toHaveBeenCalled()
})

it('filters by permission and sorts used keys even with unused keys in between', async () => {
  const keys = ['2026-03-01', null, '2026-02-01', '2026-01-01'].map((date, index) => ({
    ...key,
    guid: String(index),
    name: 'Client ' + index,
    last_used_at: date,
    mcp_permissions: index === 1 ? ['control'] : [],
  }))
  await show(null, { ...access(), keys })
  const order = () => page.findAllComponents(EntryCard).map((card) => card.props('label'))
  const lastUsed = page.get('.tools nav .q-item:last-child')
  await lastUsed.trigger('click')
  expect(order()).toEqual(['Client 1', 'Client 3', 'Client 2', 'Client 0'])
  await lastUsed.trigger('click')
  expect(order()).toEqual(['Client 0', 'Client 2', 'Client 3', 'Client 1'])
  await page.get('.tools input').setValue(de.mcp.labels.control)
  expect(order()).toEqual(['Client 1'])
})

it.each([null, 'chosen'])(
  'keeps an issued key out of the list and clears the dialog for %s',
  async (owner) => {
    svc.createMcpKey.mockResolvedValue({ ...key, key: 'example_once' })
    await show(owner)
    expect(page.text()).toContain(owner ? de.mcp.empty : de.integrations.empty)
    await page.get('.floating-add-button').trigger('click')
    await page.get('input:not([readonly])').setValue('Client')
    await page.get('[role=checkbox]').trigger('click')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(svc.createMcpKey).toHaveBeenCalledWith(owner, 'Client', ['control'])
    expect(page.getComponent(EntryCard).text()).not.toContain('example_once')
    expect(page.vm.access.keys[0]).not.toHaveProperty('key')
    expect(page.get('textarea').element.value).toBe('example_once')
    expect(copy).not.toHaveBeenCalled()
    await page.get('button[aria-label="Schlüssel kopieren"]').trigger('click')
    expect(copy).toHaveBeenCalledWith('example_once', expect.any(Object))
    await page.get('.key-dialog .q-card__actions button').trigger('click')
    await flushPromises()
    expect(page.findComponent(CreateKeyDialog).exists()).toBe(false)
    await page.get('.floating-add-button').trigger('click')
    expect(page.get('input:not([readonly])').element.value).toBe('')
    expect(page.find('[aria-checked=true]').exists()).toBe(false)
    expect(page.find('textarea').exists()).toBe(false)
  },
)

it('allows revocation only after confirmation when the administrator has disabled access', async () => {
  await show('chosen', { ...access(), enabled: false, keys: [key] })
  expect(page.text()).toContain(de.mcp.blocked)
  expect(page.find('.floating-add-button').exists()).toBe(false)
  expect(page.findComponent(CreateKeyDialog).exists()).toBe(false)
  await page.get('button[aria-label^="Schlüssel widerrufen"]').trigger('click')
  expect(svc.revokeMcpKey).not.toHaveBeenCalled()
  const confirmation = page.getComponent(ConfirmDeleteDialog)
  expect(confirmation.props('modelValue')).toBe(true)
  svc.getMcpAccess.mockResolvedValue({ ...access(), enabled: false })
  confirmation.vm.$emit('confirm')
  await flushPromises()
  expect(svc.revokeMcpKey).toHaveBeenCalledWith('key-1', 'chosen')
  expect(page.findComponent(EntryCard).exists()).toBe(false)
})

it('keeps the form open after a failed request and grants nothing by default', async () => {
  svc.createMcpKey.mockRejectedValueOnce(new Error('offline'))
  await show()
  await page.get('.floating-add-button').trigger('click')
  await page.get('input:not([readonly])').setValue('Client')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(page.get('[role=alert]').text()).toContain(de.mcp.failed)
  expect(page.get('input:not([readonly])').element.value).toBe('Client')
  expect(svc.createMcpKey).toHaveBeenCalledWith(null, 'Client', [])
  expect(page.findComponent(EntryCard).exists()).toBe(false)
})

it.each([de, en])('has a compact label for every permission in each language', ({ mcp }) => {
  expect(Object.keys(mcp.labels).sort()).toEqual(Object.keys(mcp.permissions).sort())
})

it('allows a personal API key when the server disabled MCP and clears its secret on close', async () => {
  svc.createApiKey.mockResolvedValueOnce('display-just-once')
  await show(null, access(), false)
  expect(svc.getMcpAccess).not.toHaveBeenCalled()
  expect(svc.getConnections).toHaveBeenCalledOnce()
  expect(page.text()).toContain(de.integrations.enterCode)
  await page.get('.floating-add-button').trigger('click')
  expect(page.get('input[readonly]').element.value).toBe('https://example.invalid/api')
  expect(page.text()).not.toContain(de.mcp.hint)
  await page.get('input:not([readonly])').setValue('Living room')
  await page.findAll('[role=checkbox]').at(-1).trigger('click')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(svc.createApiKey).toHaveBeenCalledWith('Living room', [
    'catalog',
    'activity',
    'game_status',
    'game_end',
  ])
  expect(svc.createMcpKey).not.toHaveBeenCalled()
  expect(page.get('textarea').element.value).toBe('display-just-once')
  await page.get('.key-dialog .q-card__actions button').trigger('click')
  await flushPromises()
  expect(page.find('textarea').exists()).toBe(false)
  expect(page.html()).not.toContain('display-just-once')
})

it('disconnects one user-approved installation independently of manual keys', async () => {
  svc.getConnections.mockResolvedValueOnce({
    items: [
      {
        guid: 'ha-home',
        kind: 'home_assistant',
        name: 'Home Assistant',
        last_used_at: '2026-03-01',
        scopes: ['catalog', 'activity', 'game_status', 'game_start'],
      },
    ],
  })
  await show(null, { ...access(), keys: [key] })
  expect(page.findAllComponents(EntryCard)).toHaveLength(2)
  expect(page.text()).toContain(de.mcp.labels.game_start)
  expect(page.text()).not.toContain(de.mcp.labels.game_end)
  await page.get('button[aria-label^="Verbindung trennen"]').trigger('click')
  expect(svc.disconnect).not.toHaveBeenCalled()
  page.getComponent(ConfirmDeleteDialog).vm.$emit('confirm')
  await flushPromises()
  expect(svc.disconnect).toHaveBeenCalledWith('ha-home')
  expect(svc.revokeMcpKey).not.toHaveBeenCalled()
  expect(page.findAllComponents(EntryCard)).toHaveLength(1)
})

it('keeps personal connections out of the admin editor for another account', async () => {
  await show('someone-else')
  expect(svc.getConnections).not.toHaveBeenCalled()
  expect(page.text()).not.toContain(de.integrations.enterCode)
})
