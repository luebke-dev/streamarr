import { afterEach, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { createPinia } from 'pinia'
import { QForm } from 'quasar'
import de from 'src/i18n/de-DE'
import BannersSettings from '../BannersSettings.vue'
import BannerEditorDialog from '../BannerEditorDialog.vue'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
let wrapper
function render(component, props = {}) {
  wrapper = mount(component, {
    props,
    global: {
      plugins: [createPinia(), createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: { QDialog: { template: '<div><slot /></div>' }, RouterLink: true },
    },
  })
}
afterEach(() => {
  wrapper?.unmount()
  vi.clearAllMocks()
})
const banner = {
  guid: 'one',
  banner_type: 'info',
  title: 'Notice',
  message: 'Example',
  is_active: false,
  dismissible: false,
  start_date: '2026-02-28T15:22:35Z',
  end_date: null,
}

it('opens a new banner from the settings list and uses the signed-in banner feed', async () => {
  api.get.mockImplementation(async (url) => ({
    data: url.endsWith('/active') ? [] : { items: [banner], total: 1 },
  }))
  api.post.mockResolvedValue({ data: {} })
  render(BannersSettings)
  await flushPromises()
  expect(wrapper.text()).toContain('Notice')
  expect(wrapper.findComponent(BannerEditorDialog).exists()).toBe(false)
  await wrapper.get('button.floating-add-button').trigger('click')
  const form = wrapper.getComponent(BannerEditorDialog)
  await form.get('input').setValue(' Test ')
  await form.get('textarea').setValue('Welcome')
  expect(form.get('.banner-content').text()).toContain('Welcome')
  form.getComponent(QForm).vm.$emit('submit', { preventDefault: () => {} })
  await flushPromises()
  expect(api.post).toHaveBeenCalledWith(
    '/api/banners',
    expect.objectContaining({ message: 'Welcome', title: 'Test', is_active: true }),
  )
  expect(api.get).toHaveBeenCalledWith('/api/banners/active')
  expect(wrapper.findComponent(BannerEditorDialog).exists()).toBe(false)
})
it('editing a message preserves timestamps and user dismissal policy', async () => {
  api.put.mockResolvedValue({ data: {} })
  render(BannerEditorDialog, { banner })
  await wrapper.get('textarea').setValue('A change')
  wrapper.getComponent(QForm).vm.$emit('submit', { preventDefault: () => {} })
  await flushPromises()
  expect(api.put).toHaveBeenCalledWith('/api/banners/one', {
    message: 'A change',
    title: 'Notice',
    banner_type: 'info',
    dismissible: false,
    is_active: false,
  })
  expect(banner.message).toBe('Example')
  expect(wrapper.emitted('saved')).toHaveLength(1)
})
