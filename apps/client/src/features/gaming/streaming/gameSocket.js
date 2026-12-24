import { getServerUrl } from 'src/platform/authStorage'

export function resolveWebSocketUrl(websocketUrl, sid, android = false) {
  const fallbackPath = `/api/coordinator-ws/${sid}`
  let value = websocketUrl || fallbackPath
  if (android || getServerUrl()?.startsWith('https://') || location.protocol === 'https:') {
    if (/^(http|ws):/i.test(value.trim()) || /^[/\\]{2}/.test(value)) {
      throw new Error('Game connections require HTTPS and WSS')
    }
  }
  if (android && getServerUrl() && /^(https?|wss?):/.test(value)) {
    const endpoint = new URL(value)
    if (endpoint.pathname === fallbackPath) value = endpoint.pathname + endpoint.search
  }
  if (value.startsWith('ws://') || value.startsWith('wss://')) {
    return value
  }
  if (value.startsWith('http://') || value.startsWith('https://')) {
    return value.replace(/^http:/, 'ws:').replace(/^https:/, 'wss:')
  }
  const serverUrl = getServerUrl()
  if (serverUrl) {
    const absolute = new URL(value.startsWith('/') ? value : `/${value}`, serverUrl)
    return absolute
      .toString()
      .replace(/^http:/, 'ws:')
      .replace(/^https:/, 'wss:')
  }
  if (android) throw new Error('No HTTPS game server selected')
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
  const path = value.startsWith('/') ? value : `/${value}`
  return `${proto}//${location.host}${path}`
}
