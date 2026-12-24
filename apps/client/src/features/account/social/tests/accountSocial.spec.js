import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import FriendsPage from 'src/features/account/social/FriendsPage.vue'
import InviteFriendsPage from 'src/features/account/social/InviteFriendsPage.vue'
import ServiceList from 'src/shared/components/lists/EntryList.vue'
import ServiceCard from 'src/shared/components/lists/EntryCard.vue'
import ConfirmDeleteDialog from 'src/shared/components/ConfirmDeleteDialog.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'
import { SERVER_URL_KEY } from 'src/platform/authStorage'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), delete: vi.fn() }))
const copy = vi.hoisted(() => vi.fn())
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/composables/useClipboard', () => ({ useClipboard: () => ({ copy }) }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => ({ user: { guid: 'self' } }) }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify: vi.fn() }),
}))

let page
async function show(component) {
  page = mount(component, {
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: {
        QPage: { template: '<main><slot /></main>' },
        QPageSticky: { template: '<aside><slot /></aside>' },
        QDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
        ConfirmDeleteDialog: true,
        PageEndTrigger: true,
      },
    },
  })
  await flushPromises()
  return page.getComponent(ServiceList)
}
const cards = () => page.findAllComponents(ServiceCard)
const invite = (i) => ({
  guid: 'id' + i,
  token: 'private/' + i + '+',
  description: 'Team ' + i,
  created_at: '2025-01-03T08:30:00Z',
  expires_at: '2099-12-01T22:30:00Z',
  current_uses: 0,
  max_uses: 1,
  is_active: true,
})

beforeEach(() => {
  vi.resetAllMocks()
  api.delete.mockResolvedValue({})
  api.post.mockResolvedValue({ data: invite(0) })
  localStorage.setItem(SERVER_URL_KEY, 'https://library.example.org')
})

afterEach(() => {
  page?.unmount()
  localStorage.removeItem(SERVER_URL_KEY)
})

it('uses one invitations title and creates one private link from the floating button', async () => {
  api.get.mockResolvedValue({ data: { items: [], total: 0 } })
  const list = await show(InviteFriendsPage)
  expect(list.props('title')).toBe('Einladungen')
  expect(page.find('table').exists()).toBe(false)
  expect(page.find('p').text()).toBe(de.invite.noInvites)
  const add = page.get('.floating-add-button')
  expect(add.attributes('aria-label')).toBe('Link erstellen')
  await add.trigger('click')
  await flushPromises()
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/invites', {
    max_uses: 1,
    expiry_hours: 168,
  })
  expect(copy).toHaveBeenCalledWith(
    'https://library.example.org/register?invite=private%2F0%2B',
    expect.objectContaining({ successMessage: de.invite.createdAndCopied }),
  )
})

it('reveals more cards on scroll, searches all pages and never renders tokens', async () => {
  api.get
    .mockResolvedValueOnce({
      data: { items: Array.from({ length: 100 }, (_, i) => invite(i)), total: 102 },
    })
    .mockResolvedValueOnce({ data: { items: [invite(99), invite(101)], total: 102 } })
  const list = await show(InviteFriendsPage)
  expect(api.get).toHaveBeenCalledTimes(2)
  expect(api.get).toHaveBeenLastCalledWith('/api/invites', { params: { page: 2, size: 100 } })
  expect(list.props('rows')).toHaveLength(101)
  expect(cards()).toHaveLength(20)
  expect(page.html()).not.toContain('private/')
  page.getComponent(PageEndTrigger).vm.$emit('load')
  await flushPromises()
  expect(cards()).toHaveLength(40)
  await page.get('.tools input').setValue('Team 101')
  await flushPromises()
  expect(cards().map((card) => card.props('label'))).toEqual(['Team 101'])
})

it('keeps partially used links available, distinguishes expired ones and confirms revocation', async () => {
  const items = [
    { ...invite(0), current_uses: 1, max_uses: 3 },
    { ...invite(1), current_uses: 1, used_by: { first_name: 'Marie' } },
    { ...invite(2), is_active: false },
    { ...invite(3), expires_at: '2025-01-04T08:30:00Z' },
  ]
  api.get.mockResolvedValue({ data: { items, total: items.length } })
  await show(InviteFriendsPage)
  expect(page.findAll('button[aria-label^="Link kopieren"]')).toHaveLength(1)
  expect(cards()[0].text()).toContain('1 / 3')
  expect(cards()[1].text()).toContain('Marie')
  expect(cards()[2].text()).toContain('Inaktiv')
  expect(cards()[3].text()).toContain('Abgelaufen')
  await cards()[3].get('button[aria-label^="Löschen"]').trigger('click')
  expect(api.delete).not.toHaveBeenCalled()
  page.getComponent(ConfirmDeleteDialog).vm.$emit('confirm')
  await flushPromises()
  expect(api.delete).toHaveBeenCalledWith('/api/invites/id3')
})

function friends() {
  const self = { guid: 'self', first_name: 'Alex' }
  const person = (name) => ({ guid: name, first_name: name, email: name + '@example.org' })
  const data = {
    '/api/friends': [
      { guid: 'a', requester: self, addressee: person('Ava') },
      { guid: 'b', requester: person('Bela'), addressee: self },
    ],
    '/api/friends/pending': [{ guid: 'in', requester: person('Chris'), addressee: self }],
    '/api/friends/sent': [{ guid: 'out', requester: self, addressee: person('Dana') }],
  }
  api.get.mockImplementation(async (path) => ({ data: data[path] }))
  return show(FriendsPage)
}

it('keeps requests and both friendship directions together without a duplicate account read', async () => {
  await friends()
  expect(api.get).toHaveBeenCalledTimes(3)
  expect(cards().map((card) => card.props('label'))).toEqual(['Chris', 'Dana', 'Ava', 'Bela'])
  expect(cards()[0].text()).toContain('Anfrage erhalten')
  expect(cards()[1].text()).toContain('Anfrage gesendet')
  await page.get('button[aria-label^="Annehmen"]').trigger('click')
  await flushPromises()
  expect(api.post).toHaveBeenCalledWith('/api/friends/in/accept')
})

it.each([
  ['Ablehnen', 'Chris', 'post', '/api/friends/in/reject'],
  ['Zurückziehen', 'Dana', 'delete', '/api/friends/out'],
  ['Entfernen', 'Bela', 'delete', '/api/friends/b'],
])('confirms %s with the right friend and action', async (action, name, method, path) => {
  await friends()
  await page.get('button[aria-label="' + action + ' · ' + name + '"]').trigger('click')
  const dialog = page.getComponent(ConfirmDeleteDialog)
  expect(dialog.props('confirmLabel')).toBe(action)
  expect(api[method]).not.toHaveBeenCalled()
  dialog.vm.$emit('confirm')
  await flushPromises()
  expect(api[method]).toHaveBeenCalledWith(path)
})

it('shows the request form only through the plus button and checks the address', async () => {
  await friends()
  expect(page.find('input[type="email"]').exists()).toBe(false)
  await page.get('.floating-add-button').trigger('click')
  const email = page.get('input[type="email"]')
  await email.setValue('bad')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.post).not.toHaveBeenCalled()
  await email.setValue('  friend@example.org  ')
  await page.get('form').trigger('submit')
  await flushPromises()
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/friends/request', {
    email: 'friend@example.org',
  })
  expect(page.find('input[type="email"]').exists()).toBe(false)
})
