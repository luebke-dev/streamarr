import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import LoginPage from 'src/features/auth/LoginPage.vue'
import { setServerUrl } from 'src/platform/authStorage'

const auth = vi.hoisted(() => ({
  initialize: vi.fn(),
  localLogin: vi.fn(),
  login: vi.fn(),
  fetchAuthStatus: vi.fn(),
}))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => 'https://streamarr.invalid',
  getServerUrl: () => 'https://streamarr.invalid',
  isNativePlatform: () => true,
  setServerUrl: vi.fn(),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() }),
  useRoute: () => ({ query: {} }),
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

afterEach(() => {
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

function mountLogin() {
  return shallowMount(LoginPage, { global: { mocks: { $t: (value) => value } } })
}

it('requires an email address before sending a local sign-in request', async () => {
  const page = mount(LoginPage, {
    global: {
      mocks: { $t: (key) => key },
      stubs: { AuthFrame: { template: '<div><slot /></div>' } },
    },
  })
  try {
    const email = page.get('input[type="email"]')
    expect(page.text()).toContain('auth.emailLabel')
    await page.get('input[type="password"]').setValue('test')
    await email.setValue('StreamPlayer')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(page.text()).toContain('auth.invalidEmail')
    expect(auth.localLogin).not.toHaveBeenCalled()

    await email.setValue('player@example.org')
    await page.get('form').trigger('submit')
    await flushPromises()
    expect(auth.localLogin).toHaveBeenCalledExactlyOnceWith('player@example.org', 'test')
  } finally {
    page.unmount()
  }
})

it('clears credentials on server change and rolls back an unavailable server', async () => {
  const page = mountLogin()
  try {
    page.vm.email = 'user@example.org'
    page.vm.password = 'test'
    page.vm.editServer()
    expect(page.vm.email).toBe('')
    expect(page.vm.password).toBe('')
    auth.fetchAuthStatus.mockRejectedValueOnce(new Error('offline'))
    page.vm.serverUrl = 'https://other.invalid/'
    await page.vm.connectServer()
    expect(auth.fetchAuthStatus).toHaveBeenCalledWith({ strict: true })
    expect(setServerUrl.mock.calls).toEqual([
      ['https://other.invalid'],
      ['https://streamarr.invalid'],
    ])
    expect(page.vm.showServerUrl).toBe(true)
    expect(page.vm.error).toBe('auth.loginOffline')
    page.vm.cancelServerChange()
    expect(page.vm.serverUrl).toBe('https://streamarr.invalid')
  } finally {
    page.unmount()
  }
})

it.each([
  [401, 'invalidCredentials'],
  [403, 'verifyBeforeLogin'],
  [422, 'loginFailed'],
  [429, 'loginRateLimited'],
  [501, 'localLoginDisabled'],
])('keeps form data out of messages and logs on HTTP %i', async (status, key) => {
  const log = vi.spyOn(console, 'error').mockImplementation(() => {})
  const error = {
    response: { status, data: { detail: [{ loc: ['body'], input: 'private form data' }] } },
    config: { data: 'private form data' },
  }
  auth.localLogin.mockRejectedValueOnce(error)
  const page = mountLogin()
  try {
    await page.vm.handleLocalLogin()
    expect(page.vm.error).toBe('auth.' + key)
    expect(JSON.stringify(log.mock.calls)).not.toContain('private form data')
  } finally {
    page.unmount()
  }
})

it('explains a network failure without including request details', async () => {
  auth.localLogin.mockRejectedValueOnce({ code: 'ERR_NETWORK', message: 'private form data' })
  const page = mountLogin()
  try {
    await page.vm.handleLocalLogin()
    expect(page.vm.error).toBe('auth.loginOffline')
  } finally {
    page.unmount()
  }
})

it.each(['handleLocalLogin', 'handleOidcLogin'])('requires HTTPS before %s', async (login) => {
  const page = mountLogin()
  try {
    page.vm.serverUrl = 'http://streamarr.invalid'
    await page.vm[login]()
    expect(page.vm.error).toBe('auth.serverAddressInvalid')
    expect(auth.localLogin).not.toHaveBeenCalled()
    expect(auth.login).not.toHaveBeenCalled()
  } finally {
    page.unmount()
  }
})
