import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, reactive, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createI18n } from 'vue-i18n'
import { expect, it, vi } from 'vitest'
import { providePageTitle, usePageTitle } from 'src/shared/navigation/usePageTitle'
import CouchModeButton from 'src/shared/navigation/CouchModeButton.vue'
import routes from 'src/router/routes'
import de from 'src/i18n/de-DE'
import en from 'src/i18n/en-US'
import {
  provideLayoutEditor,
  provideLayoutToolbar,
  useLayoutEditor,
} from 'src/features/library/home/useLayoutEditor'

vi.mock('src/features/admin/content/contentAdminService', () => ({
  getGenres: async () => [],
  getLists: async () => [],
  getPlatforms: async () => [],
}))

it('uses the toolbar color and distinguishes couch mode by icon and pressed state', async () => {
  const button = mount(CouchModeButton, { global: { mocks: { $t: (key) => key } } })
  try {
    await nextTick()
    const toggle = button.get('button')
    for (const active of [false, true]) {
      if (active) await toggle.trigger('click')
      expect(toggle.attributes('aria-pressed')).toBe(String(active))
      expect(toggle.find(active ? '.mdi-sofa' : '.mdi-sofa-outline').exists()).toBe(true)
      expect(button.getComponent({ name: 'QBtn' }).props('color')).toBeUndefined()
    }
  } finally {
    button.unmount()
  }
})

it('resolves translated titles for every main page and library without loading page data', () => {
  const router = createRouter({ history: createMemoryHistory(), routes })
  const route = reactive({ meta: {}, params: {} })
  const i18n = createI18n({ legacy: false, locale: 'de', messages: { de, en } })
  let title
  const host = mount({
    setup() {
      title = providePageTitle(route)
      return () => null
    },
  })
  const pages = routes.find((entry) => entry.path === '/').children
  for (const page of pages) {
    if (page.path.includes(':mediaType')) continue
    expect(page.meta.pageTitle, page.path).toBeTruthy()
    for (const locale of ['de', 'en']) {
      expect(i18n.global.te(page.meta.pageTitle, locale), page.path).toBe(true)
    }
  }
  for (const [path, label] of [
    ['/', 'Startseite'],
    ['/movies/', 'Filme'],
    ['/shows', 'Serien'],
    ['/games', 'Spiele'],
    ['/music', 'Musik'],
    ['/books', 'Bücher'],
    ['/history', 'Abspielhistorie'],
    ['/settings', 'Einstellungen'],
    ['/search', 'Suche'],
  ]) {
    const { meta, params } = router.resolve(path)
    Object.assign(route, { meta, params })
    expect(i18n.global.t(title.value)).toBe(label)
  }
  host.unmount()
})

it('clears a contextual title on navigation and ignores late changes from the previous page', async () => {
  const route = reactive({ meta: { pageTitle: 'listPage.list' } })
  const active = ref(true)
  const selected = ref(null)
  const page = defineComponent({
    setup() {
      usePageTitle(() => selected.value)
      return () => null
    },
  })
  let title
  const host = mount({
    setup() {
      title = providePageTitle(route)
      return () => (active.value ? h(page) : null)
    },
  })
  expect(title.value).toBe('listPage.list')
  selected.value = 'listPage.playlist'
  expect(title.value).toBe('listPage.playlist')
  active.value = false
  route.meta = { pageTitle: 'viewingHistory.title' }
  await nextTick()
  selected.value = 'listPage.list'
  expect(title.value).toBe('viewingHistory.title')
  host.unmount()
})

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
