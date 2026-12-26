import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { afterEach, beforeEach, it, expect, vi } from 'vitest'
import { reactive, nextTick } from 'vue'
import { createI18n } from 'vue-i18n'
import de from 'src/i18n/de-DE'
import EditGroupPage from 'src/features/admin/access/EditGroupPage.vue'
import EditUserPage from 'src/features/admin/users/EditUserPage.vue'
import UserGroupMembership from 'src/features/admin/users/UserGroupMembership.vue'
import UserPermissionOverridesForm from 'src/features/admin/users/UserPermissionOverridesForm.vue'
import PermissionFields from 'src/features/admin/access/PermissionFields.vue'
import UserPlaybackPreferencesForm from 'src/features/admin/users/UserPlaybackPreferencesForm.vue'
import PlaybackSkipFields from 'src/features/playback/markers/PlaybackSkipFields.vue'
import PermissionDefaultsCard from 'src/features/admin/configuration/PermissionDefaultsCard.vue'
import { groupFields, permissionDefaults } from 'src/features/admin/access/userEditOptions'
import { getActiveGroups } from 'src/shared/api/groups'
import { setGroupMembership } from 'src/features/admin/access/accessAdminService'

const push = vi.hoisted(() => vi.fn())
const notify = vi.hoisted(() => vi.fn())
const confirm = vi.hoisted(() => vi.fn())
const dialog = vi.hoisted(() => vi.fn(() => ({ onOk: confirm })))
const api = vi.hoisted(() => ({
  get: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  post: vi.fn(),
  delete: vi.fn(),
}))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('quasar', async (original) => ({
  ...(await original()),
  useQuasar: () => ({ notify, dialog }),
}))
vi.mock('vue-router', async (original) => ({
  ...(await original()),
  useRouter: () => ({ push }),
  useRoute: () => route,
}))
vi.mock('src/shared/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn() } }))
vi.mock('src/features/admin/system/systemAdminService', () => ({
  getPermissionDefaults: async () => ({ ...groupFields(), mcp_enabled: false, unrelated: true }),
  savePermissionDefaults: (values) => api.put('defaults', values),
}))

let route
let page
const user = {
  guid: 'alpha',
  first_name: 'Ada',
  last_name: 'Lovelace',
  email: 'ada@example.org',
  is_active: true,
  is_superuser: false,
}
function show(component, props = {}, stubs = {}) {
  page = mount(component, {
    props,
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de', messages: { de } })],
      stubs: {
        QPage: { template: '<main><slot/></main>' },
        QForm: { template: '<form><slot/></form>' },
        RouterLink: RouterLinkStub,
        QSelect: true,
        QInput: true,
        QToggle: true,
        ...stubs,
      },
    },
  })
}
beforeEach(() => {
  vi.clearAllMocks()
  route = reactive({ params: {} })
  api.get.mockReset()
  api.put.mockReset().mockResolvedValue({ data: {} })
  api.patch.mockResolvedValue({ data: {} })
  api.post.mockResolvedValue({ data: {} })
  api.delete.mockResolvedValue({ data: {} })
})
afterEach(() => {
  page?.unmount()
  vi.useRealTimers()
})

it('round trips a group with zero transcodes, nullable quality, favorites and custom periods', async () => {
  route.params.id = 'guests'
  const saved = {
    ...groupFields(),
    name: 'Guests',
    max_concurrent_transcodings: 0,
    max_concurrent_streams: 0,
    offline_download_limit: 0,
    playback_period_minutes: 7,
    max_audio_quality: null,
    max_video_quality: null,
    favorites_permanent: true,
  }
  api.get.mockResolvedValueOnce({ data: { ...saved, guid: 'guests', member_count: 2 } })
  show(EditGroupPage)
  await flushPromises()
  await page.vm.saveGroup()
  expect(api.patch).toHaveBeenCalledWith('/api/groups/guests', saved)
  expect(push).toHaveBeenCalledWith('/admin/groups')
})
it('prevents writing a blank or stale group when the selected group changes', async () => {
  let finish
  route.params.id = 'old'
  api.get
    .mockImplementationOnce(
      () =>
        new Promise((r) => {
          finish = r
        }),
    )
    .mockRejectedValueOnce(new Error('offline'))
  show(EditGroupPage)
  route.params.id = 'new'
  await flushPromises()
  finish({ data: { name: 'stale' } })
  await flushPromises()
  expect(page.find('form').exists()).toBe(false)
  await page.vm.saveGroup()
  expect(api.patch).not.toHaveBeenCalled()
  expect(api.post).not.toHaveBeenCalled()
})
it('keeps individual library inheritance distinct from explicit denial', async () => {
  const values = reactive(permissionDefaults(true))
  show(PermissionFields, { scope: 'user', modelValue: values })
  const toggle = page.findComponent({ name: 'QToggle' })
  toggle.vm.$emit('update:modelValue', true)
  await nextTick()
  expect(values.allowed_libraries).toEqual([])
  expect(page.text()).toContain(de.editUser.noLibraries)
  toggle.vm.$emit('update:modelValue', false)
  expect(values.allowed_libraries).toBeNull()
  const streams = page.findComponent({ name: 'QInput' })
  streams.vm.$emit('update:modelValue', '0')
  expect(values.max_concurrent_streams).toBe(0)
  streams.vm.$emit('update:modelValue', '')
  expect(values.max_concurrent_streams).toBeNull()
})
it('omits remote access and schedules even on reset, and leaves the form intact on a failed reset', async () => {
  const saved = {
    allowed_libraries: [],
    max_game_streams: 0,
    favorites_permanent: false,
    game_launchers_enabled: true,
  }
  api.get.mockResolvedValueOnce({
    data: { ...saved, remote_access_enabled: false, access_schedules: [{ start_hour: 4 }] },
  })
  show(UserPermissionOverridesForm, { userGuid: 'restricted' })
  await flushPromises()
  await page.vm.savePermissionOverrides()
  expect(api.put).toHaveBeenCalledWith('/api/users/restricted/permission-overrides', saved)
  page.vm.confirmReset()
  expect(api.put).toHaveBeenCalledTimes(1)
  api.put.mockRejectedValueOnce(new Error('failed'))
  confirm.mock.calls[0][0]()
  await flushPromises()
  expect(page.vm.permOverrides).toEqual(saved)
  const reset = api.put.mock.calls[1][1]
  expect(reset).not.toHaveProperty('remote_access_enabled')
  expect(reset).not.toHaveProperty('access_schedules')
  expect(reset).toMatchObject({
    allowed_libraries: null,
    game_launchers_enabled: false,
    mcp_enabled: null,
    favorites_permanent: null,
  })
})

it('does not send group or user-only fields from the server defaults', async () => {
  show(PermissionDefaultsCard)
  await flushPromises()
  const form = page.findComponent({ name: 'SettingsForm' })
  await form.vm.submit()
  expect(api.put).toHaveBeenCalledWith('defaults', {
    mcp_enabled: false,
    allowed_libraries: [],
    max_concurrent_streams: 1,
    max_concurrent_transcodings: 1,
    max_game_streams: 0,
    max_video_quality: 'uhd',
    max_audio_quality: 'lossless',
  })
})
it('pages the entire list of active group choices and uses the existing membership endpoints', async () => {
  api.get
    .mockResolvedValueOnce({ data: Array.from({ length: 100 }, (_, i) => ({ guid: String(i) })) })
    .mockResolvedValueOnce({ data: [{ guid: 'last' }] })
  expect((await getActiveGroups()).at(-1)).toEqual({ guid: 'last' })
  expect(api.get.mock.calls[1][1].params).toEqual({ skip: 100, limit: 100 })
  await setGroupMembership('a', 'g', true)
  await setGroupMembership('a', 'g', false)
  expect(api.post).toHaveBeenCalledWith('/api/groups/assign', { user_id: 'a', group_id: 'g' })
  expect(api.delete).toHaveBeenCalledWith('/api/groups/assign', {
    data: { user_id: 'a', group_id: 'g' },
  })
})
it('waits for confirmation before removing membership and reloads the permissions', async () => {
  api.get.mockImplementation(async (url) => ({
    data: url.endsWith('/groups') ? [{ guid: 'team', name: 'Team' }] : { group_ids: ['team'] },
  }))
  show(UserGroupMembership, { user })
  expect(api.get).not.toHaveBeenCalled()
  await page.vm.refresh()
  expect(page.vm.groups[0].member).toBe(true)
  page.vm.confirm(page.vm.groups[0])
  expect(dialog.mock.calls[0][0].message).toContain('Ada Lovelace')
  expect(api.delete).not.toHaveBeenCalled()
  await confirm.mock.calls[0][0]()
  expect(api.delete).toHaveBeenCalledTimes(1)
  expect(page.emitted('saved')).toHaveLength(1)
})
it('does not replace preferences with defaults when reading fails', async () => {
  api.get.mockRejectedValueOnce(new Error('offline'))
  show(UserPlaybackPreferencesForm, { userGuid: 'a' })
  await flushPromises()
  expect(page.find('form').exists()).toBe(false)
  expect(page.text()).toContain(de.adminSettings.errors.loadFailed)
  expect(api.put).not.toHaveBeenCalled()
})
it('keeps mixed credit choices intact when only the intro setting changes', async () => {
  const prefs = {
    skip_intro_mode: 'button',
    skip_outro_mode: 'disabled',
    skip_credits_mode: 'button',
  }
  show(PlaybackSkipFields, { prefs })
  const [intro, credits] = page.findAllComponents({ name: 'QSelect' })
  expect(intro.props('displayValue')).toBeUndefined()
  expect(credits.props('displayValue')).toBe(de.settings.skipMixed)
  intro.vm.$emit('update:modelValue', 'auto')
  credits.vm.$emit('update:modelValue', 'auto')
  expect(page.emitted('change')).toEqual([
    [{ ...prefs, skip_intro_mode: 'auto' }],
    [{ ...prefs, skip_outro_mode: 'auto', skip_credits_mode: 'auto' }],
  ])
})
it('cannot send a previous user’s form to another account during a route change', async () => {
  route.params.guid = 'alpha'
  api.get.mockResolvedValueOnce({ data: user }).mockRejectedValueOnce(new Error('offline'))
  show(EditUserPage, {}, { UserBasicInfoForm: true, UserHeaderCard: true })
  await flushPromises()
  expect(page.vm.record.guid).toBe('alpha')
  expect(api.get).toHaveBeenCalledTimes(1)
  route.params.guid = 'beta'
  await page.vm.saveAccount()
  await flushPromises()
  await page.vm.saveAccount()
  expect(api.put).not.toHaveBeenCalled()
  expect(api.post).not.toHaveBeenCalled()
  expect(page.text()).toContain(de.editUser.loadError)
})
it('uses the single account form for creation and never sends an empty local password', async () => {
  show(EditUserPage, {}, { UserBasicInfoForm: true })
  await flushPromises()
  const values = { ...user }
  delete values.guid
  Object.assign(page.vm.record, values)
  await page.vm.saveAccount()
  expect(api.post).toHaveBeenCalledWith('/api/users', values)
  expect(api.put).not.toHaveBeenCalled()
})
