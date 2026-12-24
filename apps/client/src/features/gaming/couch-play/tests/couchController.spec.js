import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { neutral } from 'src/features/gaming/controllers/gamepads'
import {
  connectController,
  controllerAppLink,
  controllerLink,
  isOwnControllerServer,
  readControllerAppLink,
  readControllerLink,
  requestController,
  takeBrowserController,
  takeController,
  watchControllerLinks,
} from 'src/features/gaming/couch-play/couchController'

const origin = 'https://controller.example.test'
const id = '1020304050607080'
const lobby = { origin, id, ticket: 'one.two.three' }
const ask = controllerLink({ session_id: id, ticket: lobby.ticket }, origin)
const approved = { session_id: 'aabbccdd00112233', ticket: 'short.pad.grant', seat: 4 }

vi.mock('src/platform/authStorage', () => ({
  getConfiguredServerUrl: () => 'https://controller.example.test',
  getServerUrl: () => 'https://link.example.test',
}))

let socket
class FakeSocket {
  static OPEN = 1
  readyState = 1
  bufferedAmount = 0
  send = vi.fn()
  close = vi.fn()
  constructor(url, protocols) {
    this.url = url
    this.protocols = protocols
    socket = this
  }
  receive(message) {
    this.onmessage({ data: JSON.stringify(message) })
  }
}
beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('WebSocket', FakeSocket)
})
afterEach(() => {
  takeController()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('one lobby per couch', () => {
  it('accepts valid HTTPS invitations and moves the code out of the browser URL once', () => {
    expect(readControllerLink(ask)).toEqual(lobby)
    for (const url of [
      ask.replace('https', 'http'),
      ask.replace('https://', 'https:'),
      ask + '\n',
      ask.replace('https://', 'https://user@'),
      ask.replace('#', '?code='),
      ask + '?track=1',
      ask.replace(id, '4/' + id),
      ask.replace('/controller#', '/auth#'),
      ask.replace('/controller#', '/x/../controller#'),
      ask.replace('/controller#', '/controller?#'),
      ask + '#invalid',
    ])
      expect(readControllerLink(url)).toBeNull()
    vi.stubGlobal('location', new URL(ask))
    const replaceState = vi.fn()
    vi.stubGlobal('history', { state: {}, replaceState })
    takeBrowserController()
    expect(replaceState).toHaveBeenCalledWith({}, '', '/controller')
    expect(takeController()).toEqual(lobby)
    expect(takeController()).toBeNull()
  })
  it('passes only the invitation to the app and distinguishes guest and account servers', () => {
    const url = controllerAppLink({ ...lobby, name: 'Private Name' }, false)
    expect(readControllerAppLink(url)).toEqual(lobby)
    const other = { ...lobby, origin: 'https://other.example.test:8443' }
    expect(readControllerAppLink(controllerAppLink(other, false))).toEqual(other)
    expect(isOwnControllerServer(other.origin)).toBe(false)
    expect(isOwnControllerServer(origin)).toBe(true)
    expect(isOwnControllerServer('https://link.example.test')).toBe(true)
    expect(readControllerAppLink(url + '?debug')).toBeNull()
    const android = controllerAppLink(lobby, true)
    expect(android).toContain(';package=dev.luebke.streamarr;')
    expect(readControllerAppLink(android.split('#')[0].replace('intent:', 'streamarr:'))).toEqual(
      lobby,
    )
    expect(android).not.toContain('Private')
  })
  it('handles a cold native launch and a second deep link without interrupting playback', async () => {
    vi.useRealTimers()
    let open
    const warn = vi.fn(),
      remove = vi.fn(),
      push = vi.fn(() => {
        expect(takeController()).toEqual({ ...lobby, app: true })
      })
    const link = { url: controllerAppLink(lobby, false) }
    const route = { path: '/' }
    vi.stubGlobal('Capacitor', {
      Plugins: {
        App: {
          getLaunchUrl: async () => link,
          addListener: (event, handler) => {
            expect(event).toBe('appUrlOpen')
            open = handler
            return { remove }
          },
        },
      },
    })
    const stop = watchControllerLinks(
      { currentRoute: { value: route }, isReady: async () => {}, push },
      warn,
    )
    await flushPromises()
    expect(push).toHaveBeenCalledWith({ name: 'couch-controller' })
    route.path = '/play/game'
    await open(link)
    expect(warn).toHaveBeenCalledWith('phoneBusy')
    expect(push).toHaveBeenCalledTimes(1)
    route.path = '/auth/login'
    const other = { ...lobby, origin: 'https://other.example.test' }
    push.mockImplementationOnce(() => expect(takeController()).toEqual({ ...other, app: true }))
    await open({ url: controllerAppLink(other, false) })
    expect(push).toHaveBeenCalledTimes(2)
    await open({ url: 'streamarr://controller/invalid' })
    expect(warn).toHaveBeenCalledWith('phoneInvalidInvite')
    expect(push).toHaveBeenCalledTimes(2)
    stop()
    await flushPromises()
    expect(remove).toHaveBeenCalledOnce()
  })

  function join() {
    const waiting = vi.fn(),
      allowed = vi.fn(),
      failed = vi.fn()
    const request = requestController(lobby, '  Alex  ', { waiting, approved: allowed, failed })
    expect(socket.url).toBe('wss://controller.example.test/api/coordinator-ws/' + id + '/pad')
    expect(socket.protocols).toEqual(['coordinator', lobby.ticket])
    socket.onopen()
    expect(socket.send).toHaveBeenCalledExactlyOnceWith('{"name":"Alex"}')
    return { request, waiting, allowed, failed }
  }
  it('connects only after the name and number are approved, including on another game host', () => {
    const { waiting, allowed, failed } = join()
    socket.receive({ pin: '0007' })
    expect(waiting).toHaveBeenCalledWith('0007')
    expect(allowed).not.toHaveBeenCalled()
    socket.receive({ approved: { ...approved, origin: 'https://other.example.test' } })
    expect(allowed).toHaveBeenCalledExactlyOnceWith({
      origin,
      id: approved.session_id,
      ticket: approved.ticket,
      screen: 4,
    })
    socket.onclose()
    expect(failed).not.toHaveBeenCalled()
  })
  it('ignores a late grant after dismissal, denial or timeout', () => {
    for (const action of ['cancel', 'deny', 'timeout']) {
      const current = join()
      socket.receive({ pin: '3141' })
      if (action === 'cancel') current.request.close()
      if (action === 'deny') socket.receive({ denied: true })
      if (action === 'timeout') vi.advanceTimersByTime(96000)
      socket.receive({ approved })
      expect(current.allowed).not.toHaveBeenCalled()
      expect(socket.close).toHaveBeenCalledOnce()
      if (action === 'cancel') expect(current.failed).not.toHaveBeenCalled()
      else
        expect(current.failed).toHaveBeenCalledWith(
          action === 'deny' ? 'phoneDenied' : 'phoneTimeout',
        )
    }
  })
  it('releases held inputs, sends only changes and stops on a missed heartbeat', () => {
    const ready = vi.fn(),
      ended = vi.fn()
    const pad = connectController(
      { origin, id: approved.session_id, ticket: approved.ticket },
      ready,
      ended,
    )
    const hold = { ...neutral, buttons: [true, ...neutral.buttons.slice(1)] }
    pad.input(hold)
    expect(socket.send).not.toHaveBeenCalled()
    socket.receive({ player: 1 })
    pad.input(hold)
    pad.input(hold)
    pad.release()
    expect(socket.send.mock.calls.map(([data]) => JSON.parse(data))).toEqual([
      { type: 'gamepadbutton', index: 0, pressed: true },
      { type: 'gamepadbutton', index: 0, pressed: false },
    ])
    vi.advanceTimersByTime(7000)
    expect(ended).toHaveBeenCalledOnce()
    socket.send.mockClear()
    pad.input(hold)
    expect(socket.send).not.toHaveBeenCalled()
  })
})
