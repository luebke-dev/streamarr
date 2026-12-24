import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useEmailLinkToken } from 'src/features/auth/useEmailLinkToken'

const route = vi.hoisted(() => ({ path: '/auth/verify-email', hash: '', query: {} }))
const replace = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ replace }),
}))

describe('email confirmation and reset links', () => {
  beforeEach(() => {
    replace.mockClear()
    route.hash = ''
    route.query = {}
  })

  it('takes the token from the fragment and immediately removes it from navigation', () => {
    route.hash = '#token=temporary'
    expect(useEmailLinkToken()).toBe('temporary')
    expect(replace).toHaveBeenCalledWith({ path: route.path, hash: '' })
  })

  it('rejects credentials in the request URL', () => {
    route.query.token = 'insecure'
    expect(useEmailLinkToken()).toBe('')
    expect(replace).not.toHaveBeenCalled()
  })
})
