import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import UsersPage from 'src/pages/admin/UsersPage.vue'
import GroupsPage from 'src/pages/admin/GroupsPage.vue'
import AdminServiceList from 'src/components/admin/AdminServiceList.vue'
import AdminServiceCard from 'src/components/admin/AdminServiceCard.vue'
import ConfirmDeleteDialog from 'src/components/ConfirmDeleteDialog.vue'
import PageEndTrigger from 'src/components/PageEndTrigger.vue'

const api = vi.hoisted(() => ({
  getUsers: vi.fn(),
  getGroups: vi.fn(),
  deleteUser: vi.fn(),
  deleteGroup: vi.fn(),
}))
const push = vi.hoisted(() => vi.fn())
vi.mock('src/services/accessAdminService', () => api)
vi.mock('src/stores/auth', () => ({ useAuthStore: () => ({ user: { guid: 'self' } }) }))
vi.mock('vue-router', async (original) => ({ ...(await original()), useRouter: () => ({ push }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: vi.fn() }),
}))

function person(i) {
  return {
    guid: String(i),
    first_name: 'Member',
    last_name: String(i),
    email: 'person' + i + '@example.org',
    is_active: true,
  }
}

let page
async function show(component = UsersPage) {
  page = mount(component, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        RouterLink: RouterLinkStub,
        ConfirmDeleteDialog: true,
        PageEndTrigger: true,
      },
    },
  })
  await flushPromises()
  return page.getComponent(AdminServiceList)
}

beforeEach(() => {
  vi.resetAllMocks()
  api.getUsers.mockResolvedValue([person('self')])
})
afterEach(() => {
  page?.unmount()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it('loads bounded pages on scroll, deduplicates entries and keeps them on refresh', async () => {
  vi.useFakeTimers()
  const records = Array.from({ length: 24 }, (_, i) => person(i))
  api.getUsers
    .mockResolvedValueOnce(records)
    .mockResolvedValueOnce([person(23), person(24)])
    .mockResolvedValueOnce(records)
    .mockResolvedValueOnce([person(24), person(25)])
  await show()
  expect(api.getUsers.mock.calls[0][0]).toMatchObject({
    page: 1,
    per_page: 24,
    order_by: 'created_at',
    order_desc: true,
  })
  const trigger = page.getComponent(PageEndTrigger)
  trigger.vm.$emit('load')
  trigger.vm.$emit('load')
  await flushPromises()
  expect(api.getUsers).toHaveBeenCalledTimes(2)
  expect(api.getUsers.mock.calls[1][0].page).toBe(2)
  expect(page.findAllComponents(AdminServiceCard)).toHaveLength(25)
  expect(page.findComponent(PageEndTrigger).exists()).toBe(false)
  await vi.advanceTimersByTimeAsync(60000)
  expect(page.findAllComponents(AdminServiceCard)).toHaveLength(26)
})

it('ignores late responses after a server search and resets to page one on sort', async () => {
  let resolve
  api.getUsers
    .mockImplementationOnce(
      () =>
        new Promise((r) => {
          resolve = r
        }),
    )
    .mockResolvedValue([person(55)])
  const list = await show()
  list.vm.filter = '  55  '
  await flushPromises()
  expect(api.getUsers.mock.calls[0][1].aborted).toBe(true)
  expect(api.getUsers.mock.calls[1][0]).toMatchObject({ search: '55', page: 1 })
  resolve([person(1)])
  await flushPromises()
  expect(page.text()).toContain('person55@')
  expect(page.text()).not.toContain('person1@')
  list.vm.sort('email')
  await flushPromises()
  expect(api.getUsers.mock.calls[2][0]).toMatchObject({
    page: 1,
    search: '55',
    order_by: 'email',
    order_desc: false,
  })
  list.vm.filter = null
  await flushPromises()
  expect(api.getUsers.mock.calls[3][0].search).toBe('')
})

it('opens details from names and does not offer deleting the signed-in administrator', async () => {
  await show()
  const card = page.getComponent(AdminServiceCard)
  expect(card.props('to')).toBe('/admin/users/self')
  expect(card.props('removable')).toBe(false)
  card.vm.$emit('edit')
  expect(push).toHaveBeenCalledWith('/admin/users/self/edit')
})

it('shows inactive groups, requests server ordering and confirms the selected group by name', async () => {
  api.getGroups
    .mockResolvedValueOnce([
      { guid: 'arch', name: 'Archive', allowed_libraries: [], is_active: false, member_count: 3 },
    ])
    .mockResolvedValue([])
  const list = await show(GroupsPage)
  expect(api.getGroups.mock.calls[0][0]).toMatchObject({
    include_inactive: true,
    limit: 24,
    skip: 0,
    order_by: 'name',
    order_desc: false,
  })
  expect(page.text()).toContain('Inaktiv')
  const card = page.getComponent(AdminServiceCard)
  expect(card.props('to')).toBe('/admin/groups/arch/edit')
  card.vm.$emit('remove')
  await flushPromises()
  const dialog = page.getComponent(ConfirmDeleteDialog)
  expect(dialog.props('message')).toContain('Archive')
  expect(api.deleteGroup).not.toHaveBeenCalled()
  dialog.vm.$emit('confirm')
  await flushPromises()
  expect(api.deleteGroup).toHaveBeenCalledWith('arch')
  expect(api.getGroups).toHaveBeenCalledTimes(2)
  list.vm.sort('member_count')
  await flushPromises()
  expect(api.getGroups.mock.calls[2][0].order_by).toBe('member_count')
})

it('shows failed requests separately from empty search results and recovers when visible', async () => {
  api.getUsers.mockRejectedValueOnce(new Error('offline'))
  await show()
  expect(page.text()).toContain(de.adminUsers.loadError)
  expect(page.text()).not.toContain(de.adminUsers.empty)
  document.dispatchEvent(new Event('visibilitychange'))
  await flushPromises()
  expect(page.text()).not.toContain(de.adminUsers.loadError)
  expect(page.text()).toContain('personself@')
})
