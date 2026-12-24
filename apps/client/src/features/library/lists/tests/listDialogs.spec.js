import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import { QInput } from 'quasar'
import en from 'src/i18n/en-US'
import EditListDialog from 'src/features/library/lists/EditListDialog.vue'
import ListItemPicker from 'src/features/library/lists/ListItemPicker.vue'

const store = vi.hoisted(() => ({
  updateList: vi.fn(async (_id, data) => data),
  searchAddableItems: vi.fn(),
  getCurrentListItems: [],
}))
vi.mock('src/features/library/lists/lists', async (original) => ({
  ...(await original()),
  useListsStore: () => store,
}))
vi.mock('src/shared/api/client', () => ({ api: {} }))

function options() {
  return {
    plugins: [createI18n({ legacy: false, locale: 'en-US', messages: { 'en-US': en } })],
    stubs: {
      ArtworkImage: true,
      QDialog: { template: '<div><slot /></div>', methods: { hide() {}, show() {} } },
    },
  }
}

it('keeps translations for unloaded languages when saving a playlist', async () => {
  const list = {
    guid: 'playlist-1',
    name: 'Old',
    name_translations: { 'de-DE': 'Filme', es: 'Cine' },
  }
  const dialog = mount(EditListDialog, { props: { list, playlist: true }, global: options() })
  const fields = dialog.findAllComponents(QInput)
  expect(fields.some((field) => field.props('modelValue') === 'Filme')).toBe(true)
  fields[0].vm.$emit('update:modelValue', 'New')
  await dialog.get('button:last-child').trigger('click')
  await flushPromises()
  expect(store.updateList).toHaveBeenCalledWith(
    list.guid,
    expect.objectContaining({ name: 'New', name_translations: list.name_translations }),
    { playlist: true },
  )
  expect(list.name).toBe('Old')
  dialog.unmount()
})

it('hides empty search feedback before typing and ignores results that arrive late', async () => {
  let resolveFirst
  store.searchAddableItems
    .mockReturnValueOnce(
      new Promise((resolve) => {
        resolveFirst = resolve
      }),
    )
    .mockResolvedValueOnce([
      { id: '9b381328-8494-4af1-941f-78ad3c5a51c0', type: 'movie', title: 'New hit' },
    ])
  const dialog = mount(ListItemPicker, { props: { listGuid: 'list-1' }, global: options() })
  expect(dialog.text()).not.toContain(en.listPage.noSearchResults)
  const search = dialog.getComponent(QInput)
  search.vm.$emit('update:modelValue', 'old')
  await flushPromises()
  search.vm.$emit('update:modelValue', 'new')
  await flushPromises()
  resolveFirst([])
  await flushPromises()
  expect(dialog.text()).toContain('New hit')
  dialog.unmount()
})
