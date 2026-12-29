import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { routeLocationKey, routerKey } from 'vue-router'
import { afterEach, expect, it, vi } from 'vitest'
import CallbackPage from '../CallbackPage.vue'

const auth = vi.hoisted(() => ({ handleLoginCallback: vi.fn() }))
vi.mock('src/shared/session/auth', () => ({ useAuthStore: () => auth }))

enableAutoUnmount(afterEach)
afterEach(() => {
  vi.useRealTimers()
  auth.handleLoginCallback.mockReset()
})

async function callback(query) {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
  const push = vi.fn()
  const page = mount(CallbackPage, {
    global: {
      provide: { [routeLocationKey]: { query }, [routerKey]: { push } },
      plugins: [
        createI18n({ legacy: false, locale: 'en-US', missingWarn: false, fallbackWarn: false }),
      ],
      stubs: { AuthFrame: { template: '<div><slot /></div>' } },
    },
  })
  await flushPromises()
  vi.runOnlyPendingTimers()
  return { page, push }
}

it.each([
  [{ return_to: '/games/123' }, '/games/123'],
  [{ return_to: '//example.org' }, '/'],
  [{ state: '/games/123' }, '/'],
])('uses only a local return_to after sign-in for %o', async (query, target) => {
  const { push } = await callback(query)
  expect(auth.handleLoginCallback).toHaveBeenCalledOnce()
  expect(push).toHaveBeenCalledWith(target)
})

it('shows a failed sign-in when the browser has no completed session', async () => {
  auth.handleLoginCallback.mockRejectedValueOnce(new Error('Missing session'))
  const { page, push } = await callback({ code: 'unused', state: 'unused' })
  expect(page.get('[role="alert"]').text()).toBe('Missing session')
  expect(push).not.toHaveBeenCalled()
})
