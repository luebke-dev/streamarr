import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import { QInput, QItem, QItemSection, QBtn, QTooltip, QIcon, QImg, QSelect, QSpinner } from 'quasar'
import de from 'src/i18n/de-DE'
import MetadataFields from '../MetadataFields.vue'
import { updateManualMetadata, getEditableMetadata } from 'src/features/library/mediaService'

vi.mock('src/features/library/mediaService', () => ({
  updateManualMetadata: vi.fn(),
  getEditableMetadata: vi.fn(),
}))
const source = [
  { key: 'description', value: 'Source text', kind: 'textarea', locked: false },
  { key: 'release_date', value: '2021-08-03', kind: 'date', locked: false },
  { key: 'poster_path', value: null, kind: 'poster', locked: true },
  { key: 'backdrop_path', value: null, kind: 'backdrop', locked: false },
]
let wrapper
async function render(fields = source, media_type = 'GAMES') {
  getEditableMetadata.mockResolvedValue({ language: null, languages: ['de', 'en'], fields })
  wrapper = mount(MetadataFields, {
    props: { item: { guid: 'id', media_type, description: 'Deutsche Übersetzung' } },
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      components: { QInput, QItem, QItemSection, QBtn, QTooltip, QIcon, QImg, QSelect, QSpinner },
    },
  })
  await flushPromises()
  return wrapper
}

afterEach(() => {
  wrapper.unmount()
  vi.resetAllMocks()
})

it('shows originals, locks custom edits and sends only deliberately changed fields', async () => {
  const view = await render()
  expect(view.get('textarea').element.value).toBe('Source text')
  expect(view.get('input[type=date]').element.value).toBe('2021-08-03')
  const locks = view.findAll('button[aria-pressed]')
  expect(locks.map((b) => b.attributes('aria-pressed'))).toEqual([
    'false',
    'false',
    'true',
    'false',
  ])
  await view.get('textarea').setValue('Eigener Text')
  expect(locks[0].attributes('aria-pressed')).toBe('true')
  await locks[2].trigger('click')
  await view.get('form').trigger('submit')
  await flushPromises()
  expect(updateManualMetadata).toHaveBeenCalledExactlyOnceWith('id', {
    description: 'Eigener Text',
    field_locks: { description: true, poster_path: false },
  })
  expect(view.emitted('media-updated')).toHaveLength(1)
})

it('reuses the artwork editor and never writes a translated description on lock changes', async () => {
  const view = await render()
  await view.findAllComponents(QItem)[1].trigger('click')
  expect(view.emitted('edit-artwork')).toEqual([['backdrop']])
  await view.findAll('button[aria-pressed]')[3].trigger('click')
  await view.get('form').trigger('submit')
  expect(updateManualMetadata).toHaveBeenCalledExactlyOnceWith('id', {
    field_locks: { backdrop_path: true },
  })
})

it('edits one language without touching the source, preserving a draft across live updates', async () => {
  const view = await render(source, 'EPISODES')
  getEditableMetadata.mockResolvedValueOnce({
    language: 'de',
    languages: ['de', 'en'],
    fields: [{ ...source[0], value: 'Übersetzung' }],
  })
  const select = view.getComponent(QSelect)
  select.vm.$emit('update:modelValue', 'de')
  await flushPromises()
  expect(getEditableMetadata).toHaveBeenLastCalledWith('id', 'de')
  expect(view.get('textarea').element.value).toBe('Übersetzung')
  await view.get('textarea').setValue('Eigen')
  await view.setProps({ item: { guid: 'id', media_type: 'EPISODES', description: 'Anbieter' } })
  expect(select.props('disable')).toBe(true)
  expect(view.get('textarea').element.value).toBe('Eigen')
  expect(view.find('input[type=date]').exists()).toBe(false)
  await view.get('form').trigger('submit')
  await flushPromises()
  expect(updateManualMetadata).toHaveBeenCalledExactlyOnceWith('id', {
    language: 'de',
    description: 'Eigen',
    field_locks: { description: true },
  })
})

it('keeps numeric and named list attributes separate from genre relationships', async () => {
  const view = await render(
    [
      { key: 'genres', kind: 'list', locked: false, value: ['Drama'] },
      {
        key: 'runtime',
        kind: 'number',
        attribute: true,
        maximum: 100000,
        locked: false,
        value: 100,
      },
      {
        key: 'production_companies',
        kind: 'list',
        attribute: true,
        locked: false,
        value: ['Studio'],
      },
    ],
    'MOVIES',
  )
  const [, genres, companies] = view.findAllComponents(QSelect)
  genres.vm.$emit('update:modelValue', ['Crime', 'Crime'])
  companies.vm.$emit('update:modelValue', ['Studio', 'Other'])
  await view.get('input[type=number]').setValue('0')
  await view.get('form').trigger('submit')
  await flushPromises()
  expect(updateManualMetadata).toHaveBeenCalledExactlyOnceWith('id', {
    genres: ['Crime'],
    attributes: { runtime: 0, production_companies: ['Studio', 'Other'] },
    field_locks: { genres: true, runtime: true, production_companies: true },
  })
})

it('leaves a failed edit in place and clears it when switching to another item', async () => {
  const view = await render()
  updateManualMetadata.mockRejectedValueOnce(new Error())
  await view.get('textarea').setValue('Draft')
  await view.get('form').trigger('submit')
  await flushPromises()
  expect(view.find('[role=alert]').exists()).toBe(true)
  expect(view.get('textarea').element.value).toBe('Draft')
  await view.setProps({ item: { guid: 'another' } })
  await flushPromises()
  expect(view.get('textarea').element.value).toBe('Source text')
  expect(view.find('[role=alert]').exists()).toBe(false)
})
