import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { createI18n, useI18n } from 'vue-i18n'
import { h, nextTick, reactive } from 'vue'
import { Dialog, Notify } from 'quasar'
import { accountPermissions } from 'src/shared/session/accountPermissions'
import SecuritySection from 'src/features/account/SecuritySection.vue'
import { getCurrentUser, updateUserPassword, deleteUser } from 'src/shared/session/userApi'
import AccountButton from 'src/features/account/AccountButton.vue'
import PageToolbarTitle from 'src/shared/navigation/PageToolbarTitle.vue'
import { providePageTitle } from 'src/shared/navigation/usePageTitle'
import Settings from 'src/features/account/UserSettingsPage.vue'
import AvatarField from 'src/features/account/AvatarField.vue'
import QrScanner from 'src/features/devices/QrScanner.vue'
import UserAvatar from 'src/shared/components/UserAvatar.vue'
import { getInitials } from 'src/shared/utils/userDisplay'
import de from 'src/i18n/de-DE'

const user = {
  guid: 'self-1',
  first_name: 'Ada',
  last_name: 'Lovelace',
  preferred_username: 'Countess',
  email: 'ada@example.org',
  picture: null,
  created_at: '2025-01-01',
}
const auth = reactive({
  isAuthenticated: true,
  isSuperuser: false,
  user: { ...user },
  logout: vi.fn(),
  updateLanguageSettings: vi.fn(),
})
const settings = reactive({
  setLanguage: vi.fn(),
  fetchSubscriptionSettings: vi.fn(),
  fetchInviteSettings: vi.fn(),
  isFriendsEnabled: false,
  isInvitesEnabled: false,
  isSubscriptionsEnabled: false,
})
const route = reactive({ path: '/settings', query: {}, meta: { pageTitle: 'settings.title' } })
const replace = vi.fn()
const write = vi.fn()
const pick = vi.fn()
const scheduleReload = vi.fn()
vi.mock('quasar', async (real) => ({
  ...(await real()),
  Dialog: { create: vi.fn() },
  Notify: { create: vi.fn() },
}))
vi.mock('src/shared/session/accountPermissions', () => ({
  accountPermissions: vi.fn(async () => null),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('src/features/settings/settings', () => ({ useSettingsStore: () => settings }))
vi.mock('src/shared/session/userApi', () => ({
  getCurrentUser: vi.fn(async () => ({ ...user })),
  updateUser: (...args) => write(...args),
  deleteUser: vi.fn(),
  updateUserPassword: vi.fn(),
}))
vi.mock('src/features/account/profileThumbnail', () => ({ profileThumbnail: (file) => pick(file) }))
vi.mock('vue-router', async (real) => ({
  ...(await real()),
  useRoute: () => route,
  useRouter: () => ({ replace }),
}))
vi.mock('src/features/account/devices/DevicesSection.vue', () => ({
  default: { template: '<span />', setup: () => ({ scheduleReload }) },
}))
vi.mock('src/features/account/integrations/IntegrationAccess.vue', () => ({
  default: { template: '<span />' },
}))
vi.mock('src/features/account/playback/PlaybackSection.vue', () => ({
  default: { template: '<span />' },
}))
vi.mock('src/features/account/gaming/GamingSection.vue', () => ({
  default: { template: '<span />' },
}))
vi.mock('src/features/account/playback/HomeSection.vue', () => ({
  default: { template: '<span />' },
}))
vi.mock('src/features/account/appearance/AppearanceSection.vue', () => ({
  default: { template: '<span />' },
}))

let wrapper
async function render(component, props = {}) {
  const i18n = createI18n({ legacy: false, locale: 'de', messages: { de } })
  wrapper = mount(component, {
    props,
    global: {
      plugins: [i18n],
      stubs: {
        RouterLink: RouterLinkStub,
        QPage: { template: '<main><slot /></main>' },
        QTooltip: true,
        DesktopReportDialog: true,
      },
    },
  })
  await flushPromises()
  return wrapper
}
beforeEach(() => {
  auth.qrLoginEnabled = false
  Object.assign(auth, { user: { ...user }, isAuthenticated: true, isSuperuser: false })
  Object.assign(settings, {
    isFriendsEnabled: false,
    isInvitesEnabled: false,
    isSubscriptionsEnabled: false,
  })
  route.query = {}
  vi.clearAllMocks()
})
afterEach(() => {
  wrapper?.unmount()
  vi.restoreAllMocks()
})
describe('Account toolbar', () => {
  it('links straight to the overview with initials and no menu', async () => {
    const button = await render(AccountButton)
    expect(button.findComponent({ name: 'QMenu' }).exists()).toBe(false)
    expect(button.getComponent({ name: 'QBtn' }).props('to')).toBe('/settings')
    expect(button.get('.account-button').attributes('aria-label')).toContain('Einstellungen')
    expect(button.get('.user-avatar').text()).toBe('AL')
  })
  it('falls back when the provider picture fails and retries on a new picture', async () => {
    const av = await render(UserAvatar, { user: { ...user, picture: 'https://example.org/1' } })
    expect(av.get('img').attributes('referrerpolicy')).toBe('no-referrer')
    await av.get('img').trigger('error')
    expect(av.text()).toBe('AL')
    await av.setProps({ user: { ...user, picture: 'data:image/webp;base64,ZWc=' } })
    expect(av.get('img').attributes('src')).toBe('data:image/webp;base64,ZWc=')
    await av.setProps({ user: { ...user, picture: 'http://example.org/not-https' } })
    expect(av.find('img').exists()).toBe(false)
  })
  it('handles incomplete accounts without showing an email address', () => {
    expect(getInitials({ first_name: ' ', last_name: '', preferred_username: 'Ada L.' })).toBe('AL')
    expect(getInitials({ email: 'person@example.org' })).toBe('P')
    expect(getInitials({})).toBe('?')
  })
})
describe('Account overview', () => {
  it('only offers translated interfaces and keeps media preferences independent', async () => {
    route.query = { section: 'language' }
    getCurrentUser.mockResolvedValueOnce({
      ...user,
      ui_language: 'fr-FR',
      audio_languages: ['fr'],
      subtitle_language: 'ja',
    })
    const page = await render(Settings)
    const [ui, audio, subtitles] = page.findAllComponents({ name: 'QSelect' })
    expect(ui.props('options').map((item) => item.value)).toEqual(['en-US', 'de-DE'])
    expect(ui.props('modelValue')).toBe('de-DE')
    expect(audio.props('modelValue')).toEqual(['fr'])
    expect(subtitles.props('modelValue')).toBe('ja')
    expect(auth.updateLanguageSettings).not.toHaveBeenCalled()
    audio.vm.$emit('update:modelValue', ['es', 'fr'])
    await flushPromises()
    expect(auth.updateLanguageSettings).toHaveBeenLastCalledWith({ audio_languages: ['es', 'fr'] })
    subtitles.vm.$emit('update:modelValue', null)
    await flushPromises()
    expect(auth.updateLanguageSettings).toHaveBeenLastCalledWith({ subtitle_language: null })
    expect(settings.setLanguage).not.toHaveBeenCalled()
  })

  it('offers the shared scanner in the identity card even when QR sign-in is unavailable', async () => {
    const page = await render(Settings)
    const button = page.get('.identity .scan-button')
    expect(button.attributes('aria-label')).toBe('QR-Code scannen')
    expect(button.text()).toBe('')
    expect(button.find('.mdi-qrcode-scan').exists()).toBe(true)
    expect(page.find('video').exists()).toBe(false)
    auth.qrLoginEnabled = true
    await nextTick()
    expect(page.getComponent(QrScanner).props('deviceLogin')).toBe(true)
    route.query = { section: 'devices' }
    await flushPromises()
    expect(page.findAll('.scan-button')).toHaveLength(1)
    page.getComponent(QrScanner).vm.$emit('approved')
    expect(scheduleReload).toHaveBeenCalledOnce()
  })
  it('titles the current section once and ignores unavailable sections', async () => {
    const page = await render({
      setup() {
        const key = providePageTitle(route)
        const { t } = useI18n()
        return () => [
          h(PageToolbarTitle, { title: t(key.value), homeLabel: t('home') }),
          h(Settings),
        ]
      },
    })
    for (const [section, title] of [
      [undefined, 'Einstellungen'],
      ['profile', 'Profil'],
      ['security', 'Sicherheit'],
      ['devices', 'Meine Geräte'],
      ['integrations', 'Integrationen'],
      ['home', 'Startseite und Bibliotheken'],
      ['appearance', 'Darstellung'],
      ['language', 'Sprachen'],
      ['playback', 'Wiedergabe'],
      ['gaming', 'Cloud Gaming'],
      ['administration', 'Einstellungen'],
      ['updates', 'Einstellungen'],
      [undefined, 'Einstellungen'],
    ]) {
      route.query = { section }
      await flushPromises()
      expect(page.get('.toolbar-heading h1').text()).toBe(title)
      expect(page.findAll('h1')).toHaveLength(1)
      expect(page.find('.settings-heading h2').exists()).toBe(false)
      const links = page.get('.account-content').findAllComponents(RouterLinkStub)
      expect(links.map((link) => link.text())).not.toContain('Einstellungen')
    }
  })

  it.each([
    [null, de.settings.unlimitedAge],
    [0, de.settings.allAgesOnly],
    [12, 'Bis 12 Jahre'],
  ])('shows the read-only age limit (%s) only on the profile', async (age, label) => {
    getCurrentUser.mockResolvedValueOnce({ ...user, parental_max_age: null })
    accountPermissions.mockResolvedValueOnce({
      parental_max_age: age,
      age_sources: age == null ? [] : [{ group: 'Kinder', age }],
      allowed_libraries: ['games'],
    })
    route.query = { section: 'profile' }
    const page = await render(Settings)
    const panel = page
      .findAll('.q-card')
      .find((card) => card.text().includes(de.settings.parentalControl))
    const ageRule = panel.get('.age-rule')
    expect(panel.text()).toContain(de.access.ctaAccount)
    expect(page.findAll('.age-rule')).toHaveLength(1)
    expect(ageRule.get('.q-badge').text()).toBe(label)
    if (age != null) expect(ageRule.text()).toContain('Kinder')
    expect(panel.text()).toContain(de.settings.ageManaged)
    expect(ageRule.find('input, button, select, [role="combobox"]').exists()).toBe(false)

    route.query = { section: 'playback' }
    await nextTick()
    expect(page.text()).not.toContain(de.settings.parentalControl)
    expect(page.text()).not.toContain(de.settings.ageManaged)
  })

  it('shows history once and gates the existing feature and admin destinations', async () => {
    const page = await render(Settings)
    const paths = () =>
      page
        .findAllComponents(RouterLinkStub)
        .map((r) => r.props('to'))
        .filter((t) => typeof t === 'string')
    expect(paths()).toEqual(['/history', '/statistics', '/requests', '/issues'])
    expect(settings.fetchSubscriptionSettings).toHaveBeenCalledOnce()
    expect(settings.fetchInviteSettings).toHaveBeenCalledOnce()
    Object.assign(settings, {
      isInvitesEnabled: true,
      isSubscriptionsEnabled: true,
      isFriendsEnabled: true,
    })
    auth.isSuperuser = true
    await nextTick()
    expect(paths().sort()).toEqual([
      '/admin',
      '/friends',
      '/history',
      '/invite-a-friend',
      '/issues',
      '/membership',
      '/requests',
      '/statistics',
    ])
    expect(page.get('nav').text()).toContain('Abspielhistorie')
    route.query = { section: 'administration' }
    await nextTick()
    expect(page.find('.has-selection').exists()).toBe(false)
    auth.isSuperuser = false
    settings.isInvitesEnabled = false
    await nextTick()
    expect(paths().sort()).toEqual([
      '/friends',
      '/history',
      '/issues',
      '/membership',
      '/requests',
      '/statistics',
    ])
  })
  it('asks before logging out', async () => {
    const page = await render(Settings)
    const onOk = vi.fn()
    vi.spyOn(Dialog, 'create').mockReturnValue({ onOk })
    await page.get('.account-signout').trigger('click')
    expect(auth.logout).not.toHaveBeenCalled()
    await onOk.mock.calls[0][0]()
    expect(auth.logout).toHaveBeenCalledOnce()
    expect(replace).toHaveBeenCalledWith('/auth/login')
  })
  it('saves a thumbnail only on confirmation and propagates the server picture to the toolbar', async () => {
    const page = await render(Settings)
    vi.spyOn(Notify, 'create').mockImplementation(() => {})
    const field = page.getComponent(AvatarField)
    const selector = field.get('input')
    const file = new File(['fake'], 'face.png', { type: 'image/png' })
    Object.defineProperty(selector.element, 'files', { value: [file] })
    pick.mockResolvedValue('dGh1bWI=')
    await selector.trigger('change')
    await flushPromises()
    expect(pick).toHaveBeenCalledWith(file)
    expect(field.get('img').attributes('src')).toBe('data:image/png;base64,dGh1bWI=')
    expect(write).not.toHaveBeenCalled()
    expect(auth.user.picture).toBeNull()
    const picture = 'data:image/webp;base64,aW1hZ2U='
    write.mockResolvedValueOnce({ ...user, picture })
    page.getComponent({ name: 'QForm' }).vm.$emit('submit')
    await flushPromises()
    expect(write).toHaveBeenCalledWith(user.guid, expect.objectContaining({ avatar: 'dGh1bWI=' }))
    expect(auth.user.picture).toBe(picture)
    expect(page.get('.identity img').attributes('src')).toBe(picture)
    await field.findAll('button').at(-1).trigger('click')
    write.mockResolvedValueOnce(user)
    page.getComponent({ name: 'QForm' }).vm.$emit('submit')
    await flushPromises()
    expect(write).toHaveBeenLastCalledWith(user.guid, expect.objectContaining({ avatar: null }))
    expect(auth.user.picture).toBeNull()
  })
})

describe('Account security', () => {
  it('only offers the local password form for accounts with a local password', async () => {
    const page = await render(SecuritySection, { account: { ...user, oidc_linked: true } })
    expect(page.find('form').exists()).toBe(false)
    expect(page.text()).toContain(de.settings.oidcPasswordInfo)
  })

  it('validates the confirmation and forgets the fields after a change', async () => {
    const page = await render(SecuritySection, { account: user })
    const [current, next, confirmation] = page.findAll('input')
    expect(current.attributes('autocomplete')).toBe('current-password')
    expect(next.attributes('autocomplete')).toBe('new-password')
    await current.setValue('initial-value')
    await next.setValue('changed-value')
    await confirmation.setValue('different-value')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(updateUserPassword).not.toHaveBeenCalled()
    await confirmation.setValue('changed-value')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(updateUserPassword).toHaveBeenCalledExactlyOnceWith(user.guid, {
      current_password: 'initial-value',
      new_password: 'changed-value',
    })
    expect(page.emitted('password-changed')).toHaveLength(1)
    expect(page.findAll('input').every((field) => !field.element.value)).toBe(true)
  })

  it('ignores a deletion confirmation after switching accounts', async () => {
    let confirm
    vi.spyOn(Dialog, 'create').mockReturnValueOnce({
      onOk: (f) => {
        confirm = f
      },
    })
    const page = await render(SecuritySection, { account: user })
    await page.findAll('button').at(-1).trigger('click')
    auth.user = { guid: 'another-account' }
    await confirm()
    expect(deleteUser).not.toHaveBeenCalled()
  })
})
