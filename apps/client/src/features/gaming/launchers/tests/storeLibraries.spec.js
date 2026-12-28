import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { QToggle } from 'quasar'
import de from 'src/i18n/de-DE'
import StoreLibraries from '../StoreLibraries.vue'
import { refreshLibrary } from '../storeLibrariesService'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
let page
function rows(status = 'ready') {
  return [
    {
      title: 'GOG',
      store: 'gog',
      status,
      share_with_admin: false,
      revision: 'displayed',
      games: [{ title: 'Same name', ref: '12', installed: false, access: 'owned', builds: [] }],
    },
  ]
}
beforeEach(() => {
  vi.resetAllMocks()
  api.get.mockResolvedValue({ data: rows() })
})
afterEach(() => page?.unmount())
async function open(owner = '') {
  page = mount(StoreLibraries, {
    attachTo: document.body,
    props: { owner },
    global: { plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })] },
  })
  await flushPromises()
  await page.get('.q-expansion-item .q-item').trigger('click')
  await flushPromises()
}
it('keeps the admin library view read only', async () => {
  await open('owner')
  expect(api.get).toHaveBeenCalledWith('/api/coordinator/store-libraries/shared/owner')
  expect(page.text()).toContain('GOG')
  expect(page.findComponent(QToggle).exists()).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
  expect(page.find('button').exists()).toBe(false)
})
it('shares only by explicit action and opens the existing private launcher after opt-in', async () => {
  api.post.mockResolvedValue({ data: { status: 'pending' } })
  await open()
  expect(api.put).not.toHaveBeenCalled()
  await page.getComponent(QToggle).trigger('click')
  await flushPromises()
  expect(api.put).toHaveBeenCalledWith('/api/coordinator/store-libraries/gog/sharing', {
    share_with_admin: true,
    revision: 'displayed',
  })
  await page
    .findAll('button')
    .find((btn) => btn.text().includes('aktualisieren'))
    .trigger('click')
  await flushPromises()
  expect(page.emitted('launch')).toEqual([['gog']])
})
it('reloads a stale list without granting new consent on retry', async () => {
  await open()
  const next = rows()
  next[0].revision = 'updated'
  next[0].games[0].title = 'Different login'
  api.get.mockResolvedValue({ data: next })
  api.put.mockRejectedValueOnce({ response: { status: 409 } })
  await page.getComponent(QToggle).trigger('click')
  await flushPromises()
  expect(api.put).toHaveBeenCalledTimes(1)
  expect(api.get).toHaveBeenCalledTimes(2)
  expect(page.get('[role="alert"]').text()).toContain('geändert')
  expect(page.getComponent(QToggle).props('modelValue')).toBe(false)
  await page.getComponent(QToggle).trigger('click')
  await flushPromises()
  expect(api.put).toHaveBeenLastCalledWith('/api/coordinator/store-libraries/gog/sharing', {
    share_with_admin: true,
    revision: 'updated',
  })
  expect(page.find('[role="alert"]').exists()).toBe(false)
})
it('never sends unrelated Steam fields to another store', async () => {
  api.post.mockResolvedValueOnce({ data: { status: 'pending' } })
  await refreshLibrary('amazon', { steam_id: 'example', key: 'unused' })
  expect(api.post).toHaveBeenCalledWith(
    '/api/coordinator/store-libraries/amazon/refresh',
    {},
    expect.any(Object),
  )
})
