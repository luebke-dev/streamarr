import { appLinks } from 'src/platform/appLinks'
import { getConfiguredServerUrl, getServerUrl } from 'src/platform/authStorage'
import { isServerAddress } from 'src/shared/utils/serverAddress'
import { neutral, sendGamepadChanges } from 'src/features/gaming/controllers/gamepads'

// A shared code only allows submitting a name. The host approves a particular
// waiting socket and only that phone receives a short-lived pad ticket.
const path = '/controller'
const sessionId = /^[a-f0-9]{16}$/
const ticketShape = /^[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+$/
let pending

export function controllerLink({ session_id: id, ticket }, server = getServerUrl(location.origin)) {
  if (!isServerAddress(server) || !sessionId.test(id) || !ticketShape.test(ticket))
    throw new Error('Invalid invitation')
  const url = new URL(path, server)
  url.hash = id + '.' + ticket
  return url.href
}

// An invitation only opens the local join form. Contact its HTTPS origin
// after the guest explicitly submits a name, without changing server profiles.
export function readControllerLink(value) {
  if (typeof value !== 'string' || value.length > 4096 || /[\\\s]/.test(value)) return null
  let url
  try {
    url = new URL(value)
  } catch {
    return null
  }
  // The host creates canonical links. Reject credentials, alternate paths,
  // query strings and URL parser repairs before accepting an invitation.
  if (url.protocol !== 'https:' || value !== url.origin + path + url.hash) return null
  const id = url.hash.slice(1, 17),
    ticket = url.hash.slice(18)
  if (url.hash[17] !== '.' || !sessionId.test(id) || !ticketShape.test(ticket)) return null
  return { origin: url.origin, id, ticket }
}

// Called before router initialization. Never put a ticket into Vue Router
// history, storage, analytics or a query string.
export function takeBrowserController() {
  if (typeof window === 'undefined' || location.pathname !== path) return
  pending = readControllerLink(location.href)
  if (location.hash || location.search) history.replaceState(history.state, '', path)
}

// Only the signed-in server may use the account's stored controller layout.
export function isOwnControllerServer(origin) {
  return [getServerUrl(), getConfiguredServerUrl(), location.origin].some(
    (server) => isServerAddress(server) && new URL(server).origin === origin,
  )
}

export async function openController(router, link) {
  const grant = { ...link, app: true }
  pending = grant
  try {
    await router.push({ name: 'couch-controller' })
  } finally {
    if (pending === grant) pending = null
  }
}

export function takeController() {
  const grant = pending
  pending = null
  return grant
}

// Pass only the lobby invitation to the app. No name, signed-in session or
// granted controller is ever included. Keep guests in their original tab.
export function controllerAppLink(
  { origin, id, ticket },
  android = /Android/i.test(navigator.userAgent),
) {
  const link = controllerLink({ session_id: id, ticket }, origin)
  const data = btoa(link).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
  if (!android) return 'streamarr://controller/' + data
  return (
    'intent://controller/' +
    data +
    '#Intent;scheme=streamarr;package=dev.luebke.streamarr;S.browser_fallback_url=' +
    encodeURIComponent(new URL('/controller#browser', origin).href) +
    ';end'
  )
}

export function readControllerAppLink(value) {
  if (typeof value !== 'string' || value.length > 5500) return null
  const encoded = /^streamarr:\/\/controller\/([a-zA-Z0-9_-]+)$/.exec(value)?.[1]
  if (!encoded) return null
  try {
    return readControllerLink(atob(encoded.replaceAll('-', '+').replaceAll('_', '/')))
  } catch {
    return null
  }
}

export function watchControllerLinks(router, warn) {
  const app = appLinks()
  if (!app?.addListener || !app?.getLaunchUrl) return () => {}
  let stopped = false,
    opening = false
  async function open(event) {
    if (!event?.url?.startsWith('streamarr://controller/') || stopped || opening) return
    opening = true
    try {
      await router.isReady()
      if (stopped) return
      const link = readControllerAppLink(event.url)
      if (!link) return warn('phoneInvalidInvite')
      const route = router.currentRoute.value
      if (
        route?.name === 'couch-controller' ||
        route?.name === 'couch-play' ||
        /^\/(offline\/)?play\//.test(route?.path || '')
      )
        return warn('phoneBusy')
      await openController(router, link)
    } finally {
      opening = false
    }
  }
  const listener = Promise.resolve(app.addListener('appUrlOpen', open)).catch(() => null)
  void app
    .getLaunchUrl()
    .then(open)
    .catch(() => {})
  return () => {
    stopped = true
    void listener.then((item) => item?.remove()).catch(() => {})
  }
}

function openSocket({ origin, id, ticket }) {
  return new WebSocket('wss://' + new URL(origin).host + '/api/coordinator-ws/' + id + '/pad', [
    'coordinator',
    ticket,
  ])
}

export function requestController(lobby, name, { waiting, approved, failed }) {
  const socket = openSocket(lobby)
  let settled = false,
    pin = false,
    timer = setTimeout(() => finish('phoneExpired'), 10000)
  function finish(reason) {
    if (settled) return
    settled = true
    clearTimeout(timer)
    socket.close()
    if (reason) failed(reason)
  }
  socket.onopen = () => {
    if (!settled) socket.send(JSON.stringify({ name: name.trim() }))
  }
  socket.onerror = socket.onclose = () => finish(pin ? 'phoneTimeout' : 'phoneExpired')
  socket.onmessage = ({ data }) => {
    if (settled) return
    let response
    try {
      response = JSON.parse(data)
    } catch {
      return finish('phoneUnavailable')
    }
    if (!pin && typeof response?.pin === 'string' && /^\d{4}$/.test(response.pin)) {
      pin = true
      clearTimeout(timer)
      timer = setTimeout(() => finish('phoneTimeout'), 95000)
      waiting(response.pin)
      return
    }
    const result = response?.approved
    if (
      !pin ||
      !result ||
      !sessionId.test(result.session_id) ||
      !ticketShape.test(result.ticket) ||
      !Number.isInteger(result.seat) ||
      result.seat < 1 ||
      result.seat > 4
    )
      return finish(response?.denied ? 'phoneDenied' : 'phoneUnavailable')
    finish()
    approved({
      origin: lobby.origin,
      id: result.session_id,
      ticket: result.ticket,
      screen: result.seat,
    })
  }
  return { close: () => finish() }
}

export function connectController(grant, ready, ended) {
  const socket = openSocket(grant)
  let previous = neutral
  let active = false,
    closed = false,
    deadline,
    heartbeat
  function input(state) {
    if (!active || socket.readyState !== WebSocket.OPEN) return
    if (socket.bufferedAmount > 8192) return close()
    previous = sendGamepadChanges(previous, state, (message) =>
      socket.send(JSON.stringify(message)),
    )
  }
  function close() {
    if (closed) return
    closed = true
    clearTimeout(deadline)
    clearInterval(heartbeat)
    if (active && socket.readyState === WebSocket.OPEN && socket.bufferedAmount <= 8192) {
      input(neutral)
    }
    active = false
    socket.close()
    ended()
  }
  function expectReply() {
    clearTimeout(deadline)
    deadline = setTimeout(close, 6500)
  }
  socket.onmessage = ({ data }) => {
    if (closed) return
    if (active && data === 'pong') return expectReply()
    if (active) return close()
    try {
      const info = JSON.parse(data)
      if (!Number.isInteger(info.player) || info.player < 1 || info.player > 4) return close()
      active = true
      expectReply()
      heartbeat = setInterval(() => {
        if (socket.readyState === WebSocket.OPEN) socket.send('ping')
      }, 1500)
      ready(info)
    } catch {
      close()
    }
  }
  socket.onclose = socket.onerror = close
  deadline = setTimeout(close, 10000)
  return { input, close, release: () => input(neutral) }
}
