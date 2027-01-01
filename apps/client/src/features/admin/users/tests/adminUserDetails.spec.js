import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { reactive, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import UserPage from 'src/features/admin/users/UserPage.vue'
import UserRecordPanel from 'src/features/admin/users/UserRecordPanel.vue'
import UserDownloadsSection from 'src/features/admin/users/UserDownloadsSection.vue'
import UserListsSection from 'src/features/admin/users/UserListsSection.vue'

const get = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api: { get } }))
vi.mock('vue-router', async (original) => ({
  ...(await original()),
  useRouter: () => ({}),
  useRoute: () => route,
}))
vi.mock('src/shared/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn() } }))

let route
let view
const result = (data) => Promise.resolve({ data })
const listPage = (page, total = 23) => ({
  items: [
    {
      guid: 'a' + page,
      name: 'List page ' + page,
      list_type: 'USER',
      visibility: 'PUBLIC',
      item_count: 11,
      like_count: 8,
    },
  ],
  total,
})
function load(path, options) {
  switch (path) {
    case '/api/users/alpha':
      return result({ guid: 'alpha', first_name: 'Ada', last_name: 'Lovelace', is_active: true })
    case '/api/groups/user/alpha/effective-permissions':
      return result({ allowed_libraries: ['games'], parental_max_age: 16 })
    case '/api/users/alpha/permission-overrides':
      return result({ allowed_libraries: null, library_rules: null, parental_max_age: null })
    case '/api/users/alpha/stats':
      return result({ total_movies_watched: 11, total_episodes_watched: 9 })
    case '/api/users/alpha/invites':
      return result({ items: [], total: 143 })
    case '/api/users/alpha/viewing-history':
    case '/api/devices/user/alpha':
      return result({ items: [], total: 0 })
    case '/api/downloads/queue':
      return result({ items: [], total: 0 })
    case '/api/users/alpha/friendships':
      return result([])
    case '/api/lists/users/alpha/lists':
      return result(listPage(options.params.page))
    default:
      throw new Error('Unexpected request to ' + path)
  }
}
async function show() {
  view = mount(UserPage, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: {
        QPage: { template: '<main><slot/></main>' },
        QResizeObserver: true,
        UserAvatar: true,
        RouterLink: RouterLinkStub,
        QDialog: {
          props: ['modelValue'],
          template: '<div v-if="modelValue" role="dialog"><slot /></div>',
        },
        ArtworkImage: true,
      },
    },
  })
  await flushPromises()
}
async function tab(name) {
  const selected = view
    .findAll('.access-tabs .q-tab')
    .find((button) => button.text() === de.adminUserPage[name])
  await selected.trigger('click')
  await flushPromises()
}
beforeEach(() => {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  route = reactive({ params: { guid: 'alpha' } })
  get.mockReset().mockImplementation(load)
})
afterEach(() => {
  view?.unmount()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('only reads the profile on entry and loads device sessions separately', async () => {
  await show()
  expect(get.mock.calls.map(([url]) => url)).toEqual(['/api/users/alpha'])
  await tab('devices')
  expect(get).toHaveBeenLastCalledWith('/api/devices/user/alpha', {
    params: { page: 1, page_size: 10 },
  })
  expect(get).toHaveBeenCalledTimes(2)
  expect(view.text()).toContain(de.adminUserPage.noDevices)
})
it('opens a device session on demand and ignores late replies from another device', async () => {
  await show()
  const items = [
    { guid: 'one', name: 'Desktop' },
    { guid: 'two', name: 'Phone' },
  ]
  get.mockResolvedValueOnce({ data: { items, total: items.length } })
  await tab('devices')
  expect(get.mock.calls.map(([url]) => url)).toEqual([
    '/api/users/alpha',
    '/api/devices/user/alpha',
  ])
  const [desktop, phone] = view.findAll('.device-link')
  let finish
  get.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
  await desktop.trigger('click')
  expect(get).toHaveBeenLastCalledWith('/api/devices/one/session')
  get.mockResolvedValueOnce({ data: { device: { device_id: 'phone-id' } } })
  await phone.trigger('click')
  await flushPromises()
  expect(get).toHaveBeenLastCalledWith('/api/devices/two/session')
  finish({ data: { device: { device_id: 'desktop-id' } } })
  await flushPromises()
  expect(view.get('[role="dialog"]').text()).toContain('phone-id')
  expect(view.get('[role="dialog"]').text()).not.toContain('desktop-id')
})
it('uses totals for visible lists and invites and defers unrelated activity until expanded', async () => {
  await show()
  await tab('activity')
  expect(view.find('.stats').text()).toContain('23')
  expect(view.find('.stats').text()).toContain('143')
  expect(get).toHaveBeenCalledWith('/api/users/alpha/invites', {
    params: { page: 1, per_page: 10 },
  })
  expect(get).not.toHaveBeenCalledWith('/api/users/alpha/friendships')
  const download = view.find('.record-toggle[aria-label="' + de.adminUserPage.downloads + '"]')
  expect(get.mock.calls.some(([path]) => path.startsWith('/api/downloads'))).toBe(false)
  await download.trigger('click')
  await flushPromises()
  expect(get).toHaveBeenLastCalledWith(
    '/api/downloads/queue',
    expect.objectContaining({
      params: {
        user_guid: 'alpha',
        page: 1,
        per_page: 10,
        order_by: 'created_at',
        order_desc: true,
      },
    }),
  )
  expect(view.text()).toContain(de.adminUserPage.noDownloads)
})
it('pages and sorts account downloads on the server and applies actual progress', async () => {
  await show()
  await tab('activity')
  const download = view.findComponent(UserDownloadsSection)
  const accountPage = {
    total: 40,
    items: [
      {
        guid: 'job',
        display_title: 'Film',
        status: 'Queued',
        progress: 5,
        live: { status: 'downloading', progress: 85 },
      },
    ],
  }
  get.mockResolvedValueOnce({ data: accountPage })
  await download.get('.record-toggle').trigger('click')
  await flushPromises()
  const panel = download.getComponent(UserRecordPanel)
  expect(panel.vm.page.rows[0]).toMatchObject({ status: 'downloading', progress: 85 })
  get.mockResolvedValueOnce({ data: accountPage })
  panel.vm.requestPage({
    pagination: {
      page: 2,
      rowsPerPage: 25,
      rowsNumber: 40,
      sortBy: 'display_title',
      descending: false,
    },
  })
  await flushPromises()
  expect(get).toHaveBeenLastCalledWith(
    '/api/downloads/queue',
    expect.objectContaining({
      params: { user_guid: 'alpha', page: 2, per_page: 25, order_by: 'label', order_desc: false },
    }),
  )
})
it('moves to the requested page, ignores delayed responses and keeps the total', async () => {
  await show()
  await tab('activity')
  const lists = view.findComponent(UserListsSection)
  await lists.get('button.record-toggle').trigger('click')
  expect(lists.text()).toContain('List page 1')
  let resolve
  get.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done
      }),
  )
  const panel = lists.findComponent(UserRecordPanel)
  panel.vm.requestPage({ pagination: { page: 2, rowsPerPage: 10, rowsNumber: 23 } })
  panel.vm.requestPage({ pagination: { page: 3, rowsPerPage: 10, rowsNumber: 23 } })
  await flushPromises()
  resolve({ data: listPage(2) })
  await flushPromises()
  expect(get).toHaveBeenLastCalledWith('/api/lists/users/alpha/lists', {
    params: { page: 3, per_page: 10 },
  })
  expect(lists.text()).toContain('List page 3')
  expect(lists.text()).not.toContain('List page 2')
  expect(view.get('.stats').text()).toContain('23')
})
it('shows a load failure instead of claiming there are no devices and retries only while visible', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  await show()
  get.mockRejectedValueOnce(new Error('offline'))
  await tab('devices')
  expect(view.text()).toContain(de.adminUserPage.sectionFailed)
  expect(view.text()).not.toContain(de.adminUserPage.noDevices)
  await tab('overview')
  const reads = get.mock.calls.length
  await vi.advanceTimersByTimeAsync(61000)
  expect(get).toHaveBeenCalledTimes(reads)
  await tab('devices')
  expect(view.text()).toContain(de.adminUserPage.noDevices)
})
it('clears private details on an account change, including when access is denied', async () => {
  await show()
  await tab('activity')
  expect(view.find('.stats').exists()).toBe(true)
  get.mockRejectedValueOnce({ response: { status: 403 } })
  route.params.guid = 'other'
  await nextTick()
  expect(view.find('.stats').exists()).toBe(false)
  await flushPromises()
  expect(view.text()).toContain(de.adminUserPage.errorForbidden)
  expect(view.text()).not.toContain('Ada')
})

it('opens one access editor on the detail page and preserves unsaved choices across tabs', async () => {
  await show()
  expect(view.findAll('.access-tabs .q-tab').map((button) => button.text())).toEqual(
    ['overview', 'access', 'activity', 'devices'].map((name) => de.adminUserPage[name]),
  )
  await tab('access')
  expect(view.text()).toContain(de.editUser.effectivePermissions)
  expect(view.text()).toContain(de.editUser.permissionOverrides)
  expect(view.text()).toContain(de.mcp.title)
  expect(view.findAllComponents({ name: 'UserGroupMembership' })).toHaveLength(1)
  expect(view.findAllComponents({ name: 'PermissionFields' })).toHaveLength(1)
  const editor = view.getComponent({ name: 'UserPermissionOverridesForm' })
  expect(editor.props('userGuid')).toBe('alpha')
  editor.vm.permOverrides.parental_max_age = 12
  await tab('overview')
  await tab('access')
  expect(
    view.getComponent({ name: 'UserPermissionOverridesForm' }).vm.permOverrides.parental_max_age,
  ).toBe(12)
  expect(
    get.mock.calls.map(([url]) => url).filter((url) => url.includes('permission-overrides')),
  ).toEqual(['/api/users/alpha/permission-overrides'])
})
