import { expect, it } from 'vitest'
import { isServerAddress, publicOrigin } from '../serverAddress'

it.each([
  ['https://Media.example.org:443/', 'https://media.example.org'],
  ['http://127.0.0.1:8080', 'http://127.0.0.1:8080'],
  ['https://[::1]:8443/', 'https://[::1]:8443'],
])('normalizes %s to a public origin', (value, origin) => {
  expect(publicOrigin(value)).toBe(origin)
})

it.each([
  '',
  null,
  'server',
  'https:server',
  'https:///server',
  'ftp://server',
  'https://user@server',
  'https://server?q=1',
  'https://server#',
  'https://ser ver',
  'https://server\\path',
  'https://server:99999',
])('rejects malformed or ambiguous address %s', (value) => {
  expect(publicOrigin(value)).toBe('')
  expect(isServerAddress(value, { requireHttps: false })).toBe(false)
})

it('allows base paths for native connections only and keeps HTTPS mandatory by default', () => {
  expect(publicOrigin('https://server/path')).toBe('')
  expect(publicOrigin('https://server/path/..')).toBe('')
  expect(isServerAddress('https://server/path')).toBe(true)
  expect(isServerAddress('http://server/path')).toBe(false)
  expect(isServerAddress('http://server/path', { requireHttps: false })).toBe(true)
})
