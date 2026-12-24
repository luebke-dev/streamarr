import { shallowMount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import LoginPage from 'src/features/auth/LoginPage.vue'

const auth = vi.hoisted(() => ({ initialize: vi.fn(), localLogin: vi.fn(), login: vi.fn() }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))
vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => 'https://streamarr.invalid',
  getServerUrl: () => 'https://streamarr.invalid',
  isNativePlatform: () => true,
  setServerUrl: vi.fn(),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({}), useRoute: () => ({ query: {} }) }))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))

afterEach(() => {
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

function mountLogin() {
  return shallowMount(LoginPage, { global: { mocks: { $t: (value) => value } } })
}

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
