import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import { QInput } from 'quasar'
import en from 'src/i18n/en-US'
import EditListDialog from 'src/features/library/lists/EditListDialog.vue'
import AddToListDialog from 'src/features/library/lists/AddToListDialog.vue'

const store = vi.hoisted(() => ({
  updateList: vi.fn(async (_id, data) => data),
  initialized: true,
  getUserLists: [{ guid: 'list-1', name: 'Games', item_count: 0 }],
  addItemToList: vi.fn(),
}))
vi.mock('src/features/library/lists/lists', async (original) => ({
  ...(await original()),
  useListsStore: () => store,
}))
vi.mock('src/shared/api/client', () => ({ api: {} }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: { guid: 'owner' } }) }))

function options() {
  return {
    plugins: [createI18n({ legacy: false, locale: 'en-US', messages: { 'en-US': en } })],
    stubs: {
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

it('adds a game directly from the media dialog to the selected list', async () => {
  const dialog = mount(AddToListDialog, {
    props: { mediaGuid: 'game-1', mediaTitle: 'Game', mediaType: 'GAMES' },
    global: options(),
  })
  await dialog.get('.q-item').trigger('click')
  await flushPromises()
  expect(store.addItemToList).toHaveBeenCalledWith('list-1', {
    item_type: 'GAME',
    item_guid: 'game-1',
  })
  dialog.unmount()
})
