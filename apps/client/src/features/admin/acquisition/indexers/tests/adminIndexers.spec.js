import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import IndexersPage from 'src/features/admin/acquisition/indexers/IndexersPage.vue'
import EntryList from 'src/shared/components/lists/EntryList.vue'
import EntryCard from 'src/shared/components/lists/EntryCard.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import IndexerFormPage from 'src/features/admin/acquisition/indexers/IndexerFormPage.vue'

const api = vi.hoisted(() => ({
  listIndexers: vi.fn(),
  getIndexer: vi.fn(),
  fetchIndexerCaps: vi.fn(),
  createIndexer: vi.fn(),
  updateIndexer: vi.fn(),
  deleteIndexer: vi.fn(),
}))
const push = vi.hoisted(() => vi.fn())
vi.mock('src/features/admin/acquisition/acquisitionAdminService', () => api)
vi.mock('vue-router', async (original) => ({
  ...(await original()),
  useRouter: () => ({ push }),
  useRoute: () => ({ params: {} }),
}))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: vi.fn() }),
}))

const source = {
  label: 'Atlas',
  type: 'newznab',
  guid: 'atlas',
  host: 'https://atlas.example.org',
  enabled: true,
  priority: 0,
  rss_enabled: true,
  last_rss_sync_at: '2026-03-01T10:00:00Z',
  api_key_configured: true,
  categories: [
    {
      label: 'Film HD',
      newznab_category_id: 2001,
      category_type: 'movie',
      language: ['de'],
      resolution: ['1080p'],
    },
    { label: 'Custom', newznab_category_id: null, category_type: 'music' },
    { label: 'Local', newznab_category_id: null, category_type: 'game', platform: 'pc' },
  ],
}

let page
async function show(embedded = false) {
  page = mount(IndexersPage, {
    props: { embedded },
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
        ConfirmDeleteDialog: true,
      },
    },
  })
  await flushPromises()
}

beforeEach(() => {
  vi.resetAllMocks()
  api.listIndexers.mockResolvedValue([source])
  api.getIndexer.mockResolvedValue(source)
})

afterEach(() => {
  page?.unmount()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it('orders separate cards by priority and only displays and searches the host and port of URLs', async () => {
  api.listIndexers.mockResolvedValue([
    { ...source, guid: 'n', label: 'Nova', priority: 20, enabled: false },
    {
      ...source,
      guid: 'b',
      label: 'Beacon',
      priority: 15,
      categories: [],
      type: 'torznab',
      supports_rss: false,
    },
    { ...source, guid: 'e', label: 'Edge', priority: 10 },
    { ...source, host: 'https://user:private@atlas.example.org:9117/secret?key=hidden' },
  ])
  await show()
  expect(page.find('table').exists()).toBe(false)
  const names = () => page.findAll('.service-name .name').map((item) => item.text())
  expect(names()).toEqual(['Atlas', 'Edge', 'Beacon', 'Nova'])
  const cards = page.findAll('.service-entry')
  expect(cards[0].get('.source-address').text()).toContain('atlas.example.org:9117')
  expect(page.html()).not.toMatch(/hidden@|user:private|secret\?key|key=hidden/)
  expect(cards[0].findAll('dd').map((item) => item.text())).toEqual(['0', '3', 'An'])
  expect(cards[0].get('.last-poll').text()).toContain('RSS')
  expect(cards[2].get('dd[aria-label]').attributes('aria-label')).toBe('Nicht unterstützt')
  expect(cards[3].find('.last-poll').exists()).toBe(false)
  const list = page.getComponent(EntryList)
  list.vm.sort('priority')
  await flushPromises()
  expect(names()[0]).toBe('Nova')
  const search = page.get('input')
  await search.setValue('key=hidden')
  expect(names()).toEqual([])
  await search.setValue('Torznab')
  expect(names()).toEqual(['Beacon'])
  await search.setValue('Film HD')
  expect(names()).toHaveLength(3)
  expect(api.fetchIndexerCaps).not.toHaveBeenCalled()
})

it('uses the existing create and edit routes and requires confirmation before deleting', async () => {
  await show()
  await page.get('.floating-add-button').trigger('click')
  expect(push).toHaveBeenLastCalledWith('/admin/indexers/create')
  const card = page.getComponent(EntryCard)
  card.vm.$emit('edit')
  expect(push).toHaveBeenLastCalledWith('/admin/indexers/atlas/edit')
  card.vm.$emit('remove')
  await flushPromises()
  const confirmation = page.getComponent(ConfirmDeleteDialog)
  expect(confirmation.props('modelValue')).toBe(true)
  expect(confirmation.props('message')).toContain('Atlas')
  expect(api.deleteIndexer).not.toHaveBeenCalled()
  api.listIndexers.mockResolvedValue([])
  confirmation.vm.$emit('confirm')
  await flushPromises()
  expect(api.deleteIndexer).toHaveBeenCalledWith('atlas')
  expect(page.find('.service-entry').exists()).toBe(false)
  expect(page.find('.tools').exists()).toBe(false)
})

it('keeps the previous data on refresh errors and recovers without testing providers', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  await show()
  api.listIndexers.mockRejectedValueOnce(new Error('offline'))
  vi.advanceTimersByTime(30000)
  await flushPromises()
  expect(page.get('[role=alert]').text()).toContain('Indexer')
  expect(page.get('.service-name').text()).toContain('Atlas')
  vi.advanceTimersByTime(30000)
  await flushPromises()
  expect(page.find('[role=alert]').exists()).toBe(false)
  const visibility = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  document.dispatchEvent(new Event('visibilitychange'))
  vi.advanceTimersByTime(60000)
  expect(api.listIndexers).toHaveBeenCalledTimes(3)
  visibility.mockReturnValue(false)
  document.dispatchEvent(new Event('visibilitychange'))
  expect(api.listIndexers).toHaveBeenCalledTimes(4)
  expect(api.fetchIndexerCaps).not.toHaveBeenCalled()
})

it('edits in setup without polling or navigating and preserves a configured key', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  await show(true)
  await page.get('.service-entry button').trigger('click')
  await flushPromises()
  const form = page.getComponent(IndexerFormPage)
  vi.advanceTimersByTime(60000)
  expect(api.listIndexers).toHaveBeenCalledTimes(1)
  await form.vm.skipTest()
  await flushPromises()
  expect(api.fetchIndexerCaps).not.toHaveBeenCalled()
  expect(form.findAll('.category-fields')).toHaveLength(3)
  await form.get('.form-actions button').trigger('click')
  await flushPromises()
  const [guid, data] = api.updateIndexer.mock.calls[0]
  expect(guid).toBe('atlas')
  expect(data).not.toHaveProperty('api_key')
  expect(data.priority).toBe(0)
  expect(data.categories).toHaveLength(3)
  expect(api.listIndexers).toHaveBeenCalledTimes(2)
  expect(page.findComponent(IndexerFormPage).exists()).toBe(false)
  expect(push).not.toHaveBeenCalled()
})

it('counts distinct available choices and retains saved language, resolution and unmatched categories', async () => {
  api.fetchIndexerCaps.mockResolvedValue({
    connected: true,
    categories: [
      {
        id: 2000,
        name: 'Movies',
        subcategories: [
          { id: 2001, name: 'HD' },
          { id: 2002, name: 'SD' },
        ],
      },
      { id: 2002, name: 'Duplicate' },
      { id: 5000, name: 'TV' },
    ],
  })
  await show(true)
  await page.get('.service-entry button').trigger('click')
  await flushPromises()
  const form = page.getComponent(IndexerFormPage)
  await form.vm.testConnection()
  await flushPromises()
  expect(form.get('[role=status]').text()).toContain('3')
  expect(form.findAll('.category-fields')).toHaveLength(3)
  const choices = form.findAll('.category-name .q-checkbox')
  expect(choices).toHaveLength(5)
  for (const index of [0, 4]) {
    await choices[index].trigger('click')
    expect(form.findAll('.category-fields')).toHaveLength(2)
    await choices[index].trigger('click')
  }
  await choices[2].trigger('click')
  await form.get('.form-actions button').trigger('click')
  await flushPromises()
  const saved = api.updateIndexer.mock.calls[0][1].categories
  expect(saved).toHaveLength(4)
  expect(saved).toEqual(
    expect.arrayContaining([
      expect.objectContaining(source.categories[0]),
      expect.objectContaining(source.categories[1]),
      expect.objectContaining(source.categories[2]),
      expect.objectContaining({ newznab_category_id: 5000, category_type: 'show' }),
    ]),
  )
})

it('does not reuse test results after changing endpoint parameters', async () => {
  api.fetchIndexerCaps.mockResolvedValue({
    connected: true,
    categories: [{ id: 2000, name: 'Movies' }],
  })
  await show(true)
  await page.get('.service-entry button').trigger('click')
  await flushPromises()
  const form = page.getComponent(IndexerFormPage)
  await form.vm.testConnection()
  await flushPromises()
  await form.findAll('.form-actions button')[1].trigger('click')
  await form.get('input[placeholder]').setValue('https://new.example.org')
  expect(form.vm.connectionResult).toBeNull()
  api.fetchIndexerCaps.mockResolvedValue({ connected: false, error: 'Unavailable' })
  await form.vm.testConnection()
  await flushPromises()
  expect(form.get('[role=alert]').text()).toContain('Unavailable')
  expect(api.updateIndexer).not.toHaveBeenCalled()
})
