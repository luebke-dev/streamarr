import { onScopeDispose } from 'vue'
import { androidGameNetwork, listenGameNetwork } from 'src/services/nativePlayerCapacitor'
import { logger } from 'src/utils/logger'

export function useGameNetwork({ linkInfo, device, syncNetwork, stream }) {
  let disposed = false
  let stopNetworkWatch, networkTimer, networkId
  let networkRevision = 0
  function onNetworkChange() {
    if (disposed) return
    const revision = ++networkRevision
    clearTimeout(networkTimer)
    networkTimer = setTimeout(async () => {
      const info = await androidGameNetwork()
      if (disposed || revision !== networkRevision || !info.id || info.id === networkId) return
      networkId = info.id
      linkInfo.value = info
      device.value = {
        ...device.value,
        network: info.network,
        cellular: info.network === 'cellular',
      }
      syncNetwork()
      try {
        await stream.handoff(info.network)
      } catch (error) {
        if (!disposed && networkId === info.id) networkId = null
        logger.debug('Network handoff failed', error)
      }
    }, 250)
  }

  async function prepareNetwork() {
    navigator.connection?.addEventListener('change', syncNetwork)
    navigator.connection?.addEventListener('typechange', syncNetwork)
    syncNetwork()
    const info = await androidGameNetwork()
    if (disposed) return
    linkInfo.value = info
    networkId = info.id
    device.value = { network: info.network, cellular: info.network === 'cellular' }
    syncNetwork()
    stopNetworkWatch = listenGameNetwork(onNetworkChange)
    onNetworkChange()
  }
  onScopeDispose(() => {
    disposed = true
    navigator.connection?.removeEventListener('change', syncNetwork)
    navigator.connection?.removeEventListener('typechange', syncNetwork)
    stopNetworkWatch?.()
    clearTimeout(networkTimer)
  })

  return { prepareNetwork }
}
