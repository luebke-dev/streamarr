import { shallowRef, watch } from 'vue'
import { getConfiguredServerUrl, getServerUrl, linkRoute } from 'src/platform/authStorage'
import { setLocalStorageItem } from 'src/shared/utils/storageQuota'

const key = (local) => 'streamarr:link:' + local
const isLinkUrl = (url) =>
  typeof url === 'string' && /^https:\/\/[a-f0-9]{32}\.link\.streamarr\.luebke\.dev$/.test(url)

// Keep route discovery strict. A server entered manually can have a trailing slash.
export function isUsingLink() {
  return isLinkUrl((getServerUrl() || location.origin).replace(/\/+$/, ''))
}

export function getLinkRoute(api) {
  return api.get('/api/system/link-route', { _routeRetry: true })
}

// Native notification jobs can run after the WebView goes to sleep on Wi-Fi.
// Only hand them a second origin confirmed by this signed-in server.
const confirmed = shallowRef(null)
export function notificationLink(owner) {
  const route = confirmed.value
  return route && route.owner === owner && route.local === getConfiguredServerUrl()
    ? route.remote
    : ''
}

async function reachable(local) {
  const controller = new AbortController()
  let timer
  try {
    const probe = fetch(local.replace(/\/+$/, '') + '/api/system/ping', {
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      signal: controller.signal,
    }).then(async (response) => response.ok && (await response.json()) === 'Streamarr')
    // Some native fetch bridges don't implement abort.
    return await Promise.race([
      probe,
      new Promise((resolve) => {
        timer = setTimeout(() => resolve(false), 1800)
      }),
    ])
  } catch {
    return false
  } finally {
    clearTimeout(timer)
    controller.abort()
  }
}

// A WebView can report the same connection type on two different networks.
let selectServerRoute
export function refreshServerRoute(transport) {
  return selectServerRoute?.(transport)
}

export async function startLinkRouting(api, auth) {
  let revision = 0
  const network = navigator.connection
  let pendingProbe

  function localReachable(local) {
    if (pendingProbe?.local !== local) {
      const probe = reachable(local).finally(() => {
        if (pendingProbe?.probe === probe) pendingProbe = null
      })
      pendingProbe = { local, probe }
    }
    return pendingProbe.probe
  }

  async function select(transport) {
    const id = ++revision
    const local = getConfiguredServerUrl()
    const remote = localStorage.getItem(key(local))
    if (!isLinkUrl(remote) || !local.startsWith('https://') || !navigator.onLine) return
    const type = typeof transport === 'string' ? transport : network?.type
    const useLink = type === 'cellular' || !(await reachable(local))
    if (id !== revision || local !== getConfiguredServerUrl() || !navigator.onLine) return
    linkRoute.value = useLink ? { local, remote } : null
  }

  async function discover() {
    const local = getConfiguredServerUrl()
    if (
      !auth.isLoggedIn ||
      confirmed.value?.owner !== auth.user?.guid ||
      confirmed.value?.local !== local
    )
      confirmed.value = null
    if (!auth.isLoggedIn || local !== getServerUrl() || !local.startsWith('https://')) return
    const owner = auth.user?.guid
    try {
      const { data, config } = await getLinkRoute(api)
      if (
        config.baseURL !== local ||
        local !== getServerUrl() ||
        !auth.isLoggedIn ||
        owner !== auth.user?.guid
      )
        return
      if (data?.url === null) localStorage.removeItem(key(local))
      else if (isLinkUrl(data?.url)) setLocalStorageItem(key(local), data.url)
      else return
      confirmed.value = data.url ? { owner, local, remote: data.url } : null
      ++revision
    } catch {
      // A transient failure or older server must not erase a known route.
    }
  }

  selectServerRoute = select
  await select()
  watch([() => auth.isLoggedIn, () => auth.user?.guid, () => getServerUrl()], discover, {
    immediate: true,
  })
  network?.addEventListener('change', select)
  network?.addEventListener('typechange', select)
  window.addEventListener('online', select)
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) void select()
  })

  return async (failed) => {
    const local = getConfiguredServerUrl()
    const remote = localStorage.getItem(key(local))
    if (!navigator.onLine || !isLinkUrl(remote) || !local.startsWith('https://')) return false
    if (failed !== local && failed !== remote) return false
    if (failed !== getServerUrl()) return true
    // A single slow request must not move all traffic off a working LAN.
    const id = revision
    const useLink = network?.type === 'cellular' || !(await localReachable(local))
    if (local !== getConfiguredServerUrl() || !navigator.onLine) return false
    if (id === revision) linkRoute.value = useLink ? { local, remote } : null
    return failed !== getServerUrl()
  }
}
