import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia, disposePinia } from 'pinia'
import { createI18n } from 'vue-i18n'
import { flushPromises, mount } from '@vue/test-utils'
import { colors, Notify } from 'quasar'
import { useAppearanceStore } from 'src/features/account/appearance/appearance'
import { applyAccountColors } from 'src/shared/utils/brandingTheme'
import AppearanceSection from 'src/features/account/appearance/AppearanceSection.vue'
import de from 'src/i18n/de-DE'

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))
vi.mock('quasar', async (real) => ({ ...(await real()), Notify: { create: vi.fn() } }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/api/responseCache', () => ({ invalidateApiCache: vi.fn() }))

const path = '/api/users/me/display-preferences/appearance'
const response = (colors) => ({ data: { custom: { colors } } })
const color = (name = 'primary') => document.body.style.getPropertyValue('--q-' + name)
let store, disconnect, pinia, wrapper

beforeEach(() => {
  Notify.create.mockClear()
  api.get.mockReset().mockResolvedValue(response({}))
  api.put.mockReset().mockResolvedValue({})
  document.body.style.setProperty('--q-primary', '#123456')
  document.documentElement.style.setProperty('--q-secondary', '#568abc')
  document.documentElement.style.setProperty('--q-accent', '#ababab')
  pinia = createPinia()
  setActivePinia(pinia)
  store = useAppearanceStore()
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  disconnect?.()
  disconnect = null
  disposePinia(pinia)
  vi.restoreAllMocks()
  document.body.removeAttribute('style')
  document.body.classList.remove('streamarr-theme-test')
  document.getElementById('streamarr-branding-css')?.remove()
  document.documentElement.removeAttribute('style')
})

async function show() {
  disconnect = store.connect()
  const i18n = createI18n({ legacy: false, locale: 'de', messages: { de } })
  wrapper = mount(AppearanceSection, { global: { plugins: [pinia, i18n] } })
  await flushPromises()
  return wrapper
}

it('changes the size immediately on this device without editing the account palette', async () => {
  const page = await show()
  const toggle = page.get('.device-scale [role="switch"]')
  expect(toggle.text()).toContain('Couchmodus')
  expect(toggle.attributes('aria-checked')).toBe('false')
  await toggle.trigger('click')
  expect(document.body.classList.contains('tv-mode')).toBe(true)
  expect(toggle.attributes('aria-checked')).toBe('true')
  expect(store.dirty).toBe(false)
  expect(api.put).not.toHaveBeenCalled()
  await toggle.trigger('click')
  expect(document.body.classList.contains('tv-mode')).toBe(false)
})

it('keeps the six library colors independent of presets and resets them without erasing the theme', async () => {
  api.get.mockResolvedValueOnce(response({ movies: '#113355', games: 'red' }))
  const page = await show()
  const fields = page.findAll('.libraries .custom-colors input')
  const reset = page.get('.libraries button')
  const variable = (key) => document.body.style.getPropertyValue('--streamarr-' + key)
  expect(fields).toHaveLength(6)
  expect(variable('library-movies')).toBe('#113355')
  expect(variable('on-library-movies')).toBe('#fff')
  expect(variable('library-games')).toBe('')
  expect(color('movies')).toBe('')
  await fields[5].setValue('#ddeeff')
  await page.findAll('.scheme')[1].trigger('click')
  expect(variable('library-audiobooks')).toBe('#DDEEFF')
  expect(variable('on-library-audiobooks')).toBe('#000')
  expect(variable('library-movies')).toBe('#113355')
  await page.findAll('.q-card__actions button')[1].trigger('click')
  await flushPromises()
  expect(api.put).toHaveBeenCalledWith(path, {
    preference_id: 'appearance',
    custom: {
      colors: {
        primary: '#29D3BB',
        secondary: '#49ACFF',
        accent: '#CFEC73',
        movies: '#113355',
        audiobooks: '#DDEEFF',
      },
    },
  })
  await reset.trigger('click')
  expect(variable('library-movies')).toBe('')
  expect(color()).toBe('#29D3BB')
  await page.findAll('.q-card__actions button')[0].trigger('click')
  expect(variable('library-movies')).toBe('#113355')
  disconnect()
  disconnect = null
  expect(variable('library-movies')).toBe('')
  expect(variable('on-library-audiobooks')).toBe('')
})

it('keeps the active palette over a late server theme and restores the new defaults on logout', async () => {
  api.get.mockResolvedValueOnce(response({ primary: '#AADDEE' }))
  disconnect = store.connect()
  await flushPromises()
  store.edit({ primary: '#223344' })
  store.setServerTheme({}, { id: 'test', colors: { primary: '#CC5522', accent: '#2211CC' } })
  expect(store.defaults.primary).toBe('#CC5522')
  expect(store.values.accent).toBe('#2211CC')
  expect(color()).toBe('#223344')
  store.discard()
  expect(color()).toBe('#AADDEE')
  disconnect()
  disconnect = null
  expect(color()).toBe('#CC5522')
})

it('previews the preset, cancels and saves only the individually edited colors', async () => {
  const page = await show()
  expect(api.get).toHaveBeenCalledExactlyOnceWith(path)
  expect(store.values).toMatchObject({
    primary: '#123456',
    secondary: '#568ABC',
    accent: '#ABABAB',
  })
  const [reset, lagoon] = page.findAll('.scheme')
  const [cancel, save] = page.findAll('.q-card__actions button')
  expect(reset.attributes('aria-pressed')).toBe('true')
  await lagoon.trigger('click')
  expect(color()).toBe('#29D3BB')
  expect(lagoon.attributes('aria-pressed')).toBe('true')
  expect(api.put).not.toHaveBeenCalled()
  await cancel.trigger('click')
  expect(color()).toBe('#123456')
  expect(color('secondary')).toBe('')
  const field = page.findAll('.custom-colors input')[1]
  await field.setValue('red')
  expect(save.attributes('disabled')).toBeDefined()
  expect(page.text()).toContain('Format #RRGGBB')
  await field.setValue('#c0ffee')
  await save.trigger('click')
  await flushPromises()
  expect(api.put).toHaveBeenCalledExactlyOnceWith(path, {
    preference_id: 'appearance',
    custom: { colors: { secondary: '#C0FFEE' } },
  })
  expect(color('secondary')).toBe('#C0FFEE')
  await reset.trigger('click')
  await save.trigger('click')
  await flushPromises()
  expect(api.put).toHaveBeenLastCalledWith(path, {
    preference_id: 'appearance',
    custom: { colors: {} },
  })
  expect(color('secondary')).toBe('')
  expect(document.documentElement.style.getPropertyValue('--q-secondary')).toBe('#568abc')
})

it('keeps the previous palette when leaving an unsuccessful preview', async () => {
  api.get.mockResolvedValueOnce(response({ primary: '#112233' }))
  api.put.mockRejectedValueOnce(new Error('offline'))
  const page = await show()
  await page.findAll('.scheme')[2].trigger('click')
  await page.findAll('.q-card__actions button')[1].trigger('click')
  await flushPromises()
  expect(Notify.create).toHaveBeenCalledWith(expect.objectContaining({ type: 'negative' }))
  expect(store.dirty).toBe(true)
  page.unmount()
  wrapper = null
  expect(color()).toBe('#112233')
  expect(store.dirty).toBe(false)
  disconnect()
  disconnect = null
  expect(color()).toBe('#123456')
  expect(document.body.classList.contains('account-primary')).toBe(false)
})

it('lets the user retry a failed load and rejects arbitrary CSS and semantic status colors', async () => {
  api.get.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(
    response({
      primary: 'var(--evil)',
      secondary: '#222222aa',
      accent: '#aabbcc',
      positive: '#ff0000',
      dark: '#ffffff',
    }),
  )
  const page = await show()
  await page.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(store.current).toEqual({ accent: '#AABBCC' })
  expect(color()).toBe('#123456')
  expect(color('positive')).toBe('')
  expect(color('dark')).toBe('')
  expect(color('accent')).toBe('#AABBCC')
})

it('does not apply pending reads or writes after an account switch', async () => {
  let releaseRead, releaseWrite
  api.get.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        releaseRead = resolve
      }),
  )
  api.put.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        releaseWrite = resolve
      }),
  )
  store.connect()()
  const closeSecond = store.connect()
  await flushPromises()
  store.edit({ primary: '#222222' })
  const pending = store.save()
  closeSecond()
  api.get.mockResolvedValueOnce(response({ primary: '#333333' }))
  disconnect = store.connect()
  await flushPromises()
  releaseRead(response({ primary: '#111111' }))
  releaseWrite({})
  expect(await pending).toBeUndefined()
  await flushPromises()
  expect(color()).toBe('#333333')
  expect(store.saving).toBe(false)
})

it('refreshes across devices without replacing an in-progress edit', async () => {
  disconnect = store.connect()
  await flushPromises()
  api.get.mockResolvedValue(response({ primary: '#FEDCBA' }))
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(color()).toBe('#FEDCBA')
  store.edit({ primary: '#445566' })
  window.dispatchEvent(new Event('online'))
  await flushPromises()
  expect(color()).toBe('#445566')
  expect(api.get).toHaveBeenCalledTimes(2)
})

it.each(['#000000', '#FFFFFF', '#757575', '#767676', '#777777', '#29D3BB'])(
  'chooses legible foregrounds even for %s',
  (primary) => {
    const undo = applyAccountColors({ primary })
    const style = document.body.style
    const a = colors.luminosity(primary)
    const b = colors.luminosity(style.getPropertyValue('--streamarr-on-primary'))
    expect((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)).toBeGreaterThanOrEqual(4.5)
    expect(colors.luminosity(style.getPropertyValue('--streamarr-primary-ink'))).toBeGreaterThan(
      0.3,
    )
    undo()
  },
)
