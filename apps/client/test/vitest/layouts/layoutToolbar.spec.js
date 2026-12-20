import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import { expect, it, vi } from 'vitest'
import {
  provideLayoutEditor,
  provideLayoutToolbar,
  useLayoutEditor,
} from 'src/composables/useLayoutEditor'

vi.mock('src/services/contentAdminService', () => ({
  getGenres: async () => [],
  getLists: async () => [],
  getPlatforms: async () => [],
}))

it('only exposes the mounted layout editor and discards late results from an old page', async () => {
  const page = ref('home')
  let toolbar
  const list = defineComponent({
    setup() {
      const editor = useLayoutEditor()
      provideLayoutEditor(editor)
      return () => null
    },
  })
  const shell = mount({
    setup() {
      toolbar = provideLayoutToolbar()
      return () => (page.value ? h(list, { key: page.value }) : null)
    },
  })
  const home = toolbar.value
  home.layoutExists.value = true
  home.toggleEditMode()
  expect(home.editMode.value).toBe(true)
  page.value = null
  await nextTick()
  expect(toolbar.value).toBeNull()
  page.value = 'movies'
  await nextTick()
  const movies = toolbar.value
  expect(movies).not.toBe(home)
  home.init('stale', [])
  expect(movies.editMode.value).toBe(false)
  expect(movies.layoutExists.value).toBe(false)
  expect(movies.layoutGuid.value).toBeNull()
  shell.unmount()
  expect(toolbar.value).toBeNull()
})
