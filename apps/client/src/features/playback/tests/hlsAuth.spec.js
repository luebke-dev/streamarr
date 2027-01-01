import { expect, it, vi } from 'vitest'
import { bindHlsAuth } from '../hlsAuth'

function fixture() {
  const events = {}
  let tech
  let source
  bindHlsAuth(
    {
      on: (name, callback) => {
        events[name] = callback
      },
      tech: () => tech,
    },
    () => source,
  )
  return {
    attach(id) {
      // The first ready event can fire inside the tech constructor, before
      // the player has stored it. Subsequent swaps create a fresh VHS transport.
      source = { url: 'https://test.invalid/api/stream/' + id + '/playlist.m3u8', token: id }
      events['xhr-hooks-ready']()
      const xhr = { onRequest: vi.fn(), offRequest: vi.fn() }
      tech = { vhs: { xhr } }
      return xhr
    },
    dispose: () => events.dispose(),
  }
}

it('authenticates the first segment and replaces only the local transport on swaps', async () => {
  const view = fixture()
  const first = view.attach('one')
  await Promise.resolve()
  expect(first.onRequest).toHaveBeenCalledOnce()
  const [send] = first.onRequest.mock.lastCall
  expect(send({ uri: 'one_000.ts', headers: { Range: 'bytes=0-0' } }).headers).toEqual({
    Range: 'bytes=0-0',
    Authorization: 'Bearer one',
  })
  expect(send({ uri: '../other/two_000.ts' }).headers).toBeUndefined()
  expect(send({ uri: 'https://remote.invalid/api/stream/one/one_000.ts' }).headers).toBeUndefined()
  const second = view.attach('two')
  await Promise.resolve()
  expect(first.offRequest).toHaveBeenCalledWith(send)
  expect(second.onRequest).toHaveBeenCalledOnce()
  const [sendNext] = second.onRequest.mock.lastCall
  expect(sendNext({ uri: 'two_000.ts' }).headers.Authorization).toBe('Bearer two')
  view.dispose()
  expect(second.offRequest).toHaveBeenCalledWith(sendNext)
})

it('does not reattach a transport disposed in the same tick', async () => {
  const view = fixture()
  const old = view.attach('old')
  view.dispose()
  await Promise.resolve()
  expect(old.onRequest).not.toHaveBeenCalled()
})
