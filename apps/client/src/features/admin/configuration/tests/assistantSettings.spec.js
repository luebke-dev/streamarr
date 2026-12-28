import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { QToggle } from 'quasar'
import de from 'src/i18n/de-DE'
import DescriptionJobs from '../DescriptionJobs.vue'
import AssistantSettings from '../AssistantSettings.vue'
import { assistantPayload, manageTranslation, tryAssistant } from '../assistantService'

const api = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), post: vi.fn(), notify: vi.fn() }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: api.notify }),
}))

function form() {
  const values = {
    enabled: false,
    prompt: 'Example instructions',
    max_tokens: 300,
    timeout_seconds: 10,
  }
  const config = {
    endpoint: 'https://models.invalid/v1',
    installation: {
      ...values,
      model: 'vision',
      automatic: false,
      max_steps: 4,
      max_minutes: 5,
    },
    translation: { ...values, model: 'text', languages: ['de'] },
  }
  return { version: 3, has_secret: true, config, defaults: structuredClone(config) }
}

let page
beforeEach(() => {
  vi.resetAllMocks()
  api.get.mockImplementation(async (path) => ({
    data: path.endsWith('translations') ? [] : form(),
  }))
  api.post.mockResolvedValue({ data: { models: ['text', 'vision'] } })
  api.put.mockImplementation(async (path, body) => ({
    data: { ...form(), config: body.config, version: 4 },
  }))
})
afterEach(() => {
  const instance = page
  page = null
  instance?.unmount()
})
async function open() {
  page = mount(AssistantSettings, {
    attachTo: document.body,
    props: { active: true },
    global: {
      config: {
        warnHandler: (msg) => {
          throw Error(msg)
        },
      },
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
    },
  })
  await flushPromises()
}

it('keeps unsaved credentials out of default settings and omits the saved key', async () => {
  const data = form()
  expect(assistantPayload(data)).toEqual({ config: data.config, clear_secret: false, version: 3 })
  expect(assistantPayload({ ...data, secret: 'edited', clear_secret: true })).not.toHaveProperty(
    'secret',
  )
  await tryAssistant(data, 'translation', 'Sample')
  expect(api.post).toHaveBeenCalledWith(
    '/api/assistant/test',
    { ...assistantPayload(data), feature: 'translation', language: 'de', sample: 'Sample' },
    { timeout: 40000 },
  )
})
it('can enable translations without granting installer access or changing the secret', async () => {
  await open()
  expect(page.get('input[type=password]').element.value).toBe('')
  const [toggle, installer, automatic] = page.findAllComponents(QToggle)
  expect(installer.props('modelValue')).toBe(false)
  expect(automatic.props('disable')).toBe(true)
  await toggle.trigger('click')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.put).toHaveBeenCalledTimes(1)
  const payload = api.put.mock.calls[0][1]
  expect(payload).not.toHaveProperty('secret')
  expect(payload.config.translation.enabled).toBe(true)
  expect(payload.config.installation).toEqual(form().config.installation)
})
it('explains screenshots on the single installer switch and saves no separate image option', async () => {
  await open()
  const toggles = page.findAllComponents(QToggle)
  expect(toggles).toHaveLength(3)
  const [, installer, automatic] = toggles
  expect(page.text()).toContain('Bildschirmaufnahmen')
  expect(automatic.props('disable')).toBe(true)
  await installer.trigger('click')
  expect(automatic.props('disable')).toBe(false)
  expect(automatic.props('modelValue')).toBe(false)
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.put.mock.calls[0][1].config.installation).toEqual({
    ...form().config.installation,
    enabled: true,
  })
})

it('switching the installer off clears automatic starts even after enabling it again', async () => {
  const values = form()
  Object.assign(values.config.installation, { enabled: true, automatic: true })
  api.get.mockImplementation(async (path) => ({
    data: path.endsWith('translations') ? [] : values,
  }))
  await open()
  const [, installer, automatic] = page.findAllComponents(QToggle)
  expect(automatic.props('modelValue')).toBe(true)
  await installer.trigger('click')
  expect(automatic.props('disable')).toBe(true)
  expect(automatic.props('modelValue')).toBe(false)
  await installer.trigger('click')
  expect(automatic.props('disable')).toBe(false)
  expect(automatic.props('modelValue')).toBe(false)
  await installer.trigger('click')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.put.mock.calls[0][1].config.installation).toEqual(form().config.installation)
})

it('presents safe errors and never displays the server response verbatim', async () => {
  api.post.mockRejectedValueOnce({ response: { data: { detail: 'unsafe full response' } } })
  await open()
  await page
    .findAll('button')
    .find((btn) => btn.text().includes('Verbindung testen'))
    .trigger('click')
  await flushPromises()
  expect(page.get('[role="alert"]').text()).toContain('Adresse')
  expect(page.text()).not.toContain('unsafe full response')
})
it('only cancels pending work and regenerates for the selected item and language', async () => {
  await manageTranslation({ state: 'running', guid: 'abc' })
  await manageTranslation({ state: 'failed', item_guid: 'item', language: 'fr' })
  expect(api.post.mock.calls.map((args) => args[0])).toEqual([
    '/api/assistant/translations/abc/cancel',
    '/api/assistant/translations/item/regenerate/fr',
  ])
})

it('ignores a delayed response for another item and uses the active ID for regeneration', async () => {
  const job = {
    title: 'Current',
    item_guid: 'new',
    guid: 'j2',
    language: 'de',
    model: 'text',
    state: 'complete',
    regenerable: true,
  }
  let delayed
  api.get.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        delayed = resolve
      }),
  )
  api.get.mockResolvedValue({ data: [job] })
  page = mount(DescriptionJobs, {
    props: { item: 'old' },
    global: { plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })] },
  })
  expect(api.get).toHaveBeenCalledWith('/api/assistant/translations', {
    params: { item_guid: 'old' },
  })
  await page.setProps({ item: 'new' })
  await flushPromises()
  delayed({ data: [{ ...job, title: 'Earlier', item_guid: 'old', language: 'es', guid: 'j1' }] })
  await flushPromises()
  expect(page.get('button').attributes('aria-label')).toContain('Current')
  expect(page.find('input').exists()).toBe(false)
  await page.get('button').trigger('click')
  await flushPromises()
  expect(api.post).toHaveBeenCalledWith('/api/assistant/translations/new/regenerate/de')
  expect(api.get).toHaveBeenLastCalledWith('/api/assistant/translations', {
    params: { item_guid: 'new' },
  })
})

it('allows cancellation but keeps regeneration disabled for a disabled language', async () => {
  const job = {
    guid: 'j',
    item_guid: 'a',
    title: 'Title',
    language: 'en',
    model: 'text',
    regenerable: false,
  }
  api.get.mockResolvedValue({
    data: [
      { ...job, state: 'complete' },
      { ...job, guid: 'j2', state: 'running' },
    ],
  })
  page = mount(DescriptionJobs, {
    props: { item: 'a' },
    global: { plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })] },
  })
  await flushPromises()
  const [regenerate, cancel] = page.findAll('button')
  expect(regenerate.attributes('disabled')).toBeDefined()
  await cancel.trigger('click')
  expect(api.post).toHaveBeenCalledWith('/api/assistant/translations/j2/cancel')
})
