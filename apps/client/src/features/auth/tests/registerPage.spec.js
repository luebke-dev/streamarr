import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { createI18n } from 'vue-i18n'
import { routeLocationKey } from 'vue-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import RegisterPage from '../RegisterPage.vue'

const api = vi.hoisted(() => ({ post: vi.fn() }))
const auth = vi.hoisted(() => ({ openRegistration: false, localAuthEnabled: true }))
vi.mock('src/shared/api/client', () => ({ api }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))

enableAutoUnmount(afterEach)
beforeEach(() => {
  api.post.mockReset()
  auth.openRegistration = false
})

function registration(query = {}, params = {}) {
  const route = reactive({ params, query })
  const page = mount(RegisterPage, {
    global: {
      provide: { [routeLocationKey]: route },
      plugins: [
        createI18n({ legacy: false, locale: 'en-US', missingWarn: false, fallbackWarn: false }),
      ],
      stubs: { AuthFrame: { template: '<div><slot /></div>' } },
    },
  })
  return { page, route }
}

it('keeps public registration closed without a link', () => {
  const { page } = registration()
  expect(page.find('form').exists()).toBe(false)
  expect(api.post).not.toHaveBeenCalled()
})

it.each([null, '', ['one', 'two'], 'expired'])(
  'never falls back to public registration for a malformed or rejected invitation (%j)',
  async (invite) => {
    auth.openRegistration = true
    api.post.mockRejectedValueOnce({ response: { status: 403 } })
    const { page } = registration({ invite })
    await flushPromises()
    expect(page.find('form').exists()).toBe(false)
    expect(page.get('[role="alert"]').text()).toBeTruthy()
    expect(api.post).toHaveBeenCalledTimes(invite === 'expired' ? 1 : 0)
  },
)

it('ignores a late validation after switching invitation links', async () => {
  const pending = Promise.withResolvers()
  api.post.mockReturnValueOnce(pending.promise).mockResolvedValueOnce({ data: { valid: false } })
  const { page, route } = registration({ invite: 'first' })
  route.query = { invite: 'second' }
  await flushPromises()
  pending.resolve({ data: { valid: true } })
  await flushPromises()
  expect(page.find('form').exists()).toBe(false)
  expect(page.get('[role="alert"]').text()).toBeTruthy()
})

it.each(['public', 'query', 'path'])(
  'submits the %s form using only the intended registration endpoint',
  async (kind) => {
    const invited = kind !== 'public'
    auth.openRegistration = !invited
    if (invited) api.post.mockResolvedValueOnce({ data: { valid: true } })
    api.post.mockResolvedValueOnce({ data: { status: 'verification_required' } })
    const { page } = registration(
      kind === 'query' ? { invite: 'demo' } : {},
      kind === 'path' ? { token: 'demo' } : {},
    )
    await flushPromises()
    if (invited) expect(api.post).toHaveBeenCalledWith('/api/invites/validate', { token: 'demo' })
    const [ui, audio, subtitles] = page.findAllComponents({ name: 'QSelect' })
    expect(ui.props('options').map((option) => option.value)).toEqual(['en-US', 'de-DE'])
    ui.vm.$emit('update:modelValue', 'de-DE')
    const selection = ['en', 'ja']
    audio.vm.$emit('update:modelValue', selection)
    subtitles.vm.$emit('update:modelValue', 'fr')
    await flushPromises()
    const up = page.findAll('button[aria-label="common.moveUp"]')
    expect(up[0].attributes('disabled')).toBeDefined()
    await up[1].trigger('click')
    expect(selection).toEqual(['en', 'ja'])
    expect(audio.props('modelValue')).toEqual(['ja', 'en'])
    expect(
      page
        .findAll('input[autocomplete]')
        .map((field) => field.attributes('autocomplete'))
        .filter((value) => value !== 'off'),
    ).toEqual(['given-name', 'family-name', 'email', 'username', 'new-password', 'new-password'])
    for (const [field, value] of [
      ['given-name', 'Test'],
      ['family-name', 'User'],
      ['email', 'user@example.org'],
    ]) {
      await page.get('input[autocomplete="' + field + '"]').setValue(value)
    }
    for (const field of page.findAll('input[autocomplete="new-password"]'))
      await field.setValue('DemoOnly42!')
    await page.get('form').trigger('submit')
    await flushPromises()
    const [path, data] = api.post.mock.calls.at(-1)
    expect(path).toBe(invited ? '/api/auth/register' : '/api/auth/register/open')
    expect(data.email).toBe('user@example.org')
    expect(data.ui_language).toBe('de-DE')
    expect(data.audio_languages).toEqual(['ja', 'en'])
    expect(data.subtitle_language).toBe('fr')
    if (invited) expect(data.invite_token).toBe('demo')
    else expect(data).not.toHaveProperty('invite_token')
    expect(page.find('form').exists()).toBe(false)
    expect(page.find('[role="status"]').exists()).toBe(true)
  },
)
