import { getStripeConfig } from 'src/shared/api/subscriptions'
import { getConfiguredServerUrl } from 'src/platform/authStorage'

let pending

// Only coalesce concurrent opens on the same server. Read fresh configuration
// on the next visit so switching servers or disabling payments takes effect.
export async function getStripe() {
  const server = getConfiguredServerUrl()
  if (pending?.server !== server) {
    pending = { server, request: loadForServer(server) }
  }
  const current = pending
  try {
    const stripe = await current.request
    return server === getConfiguredServerUrl() ? stripe : null
  } finally {
    if (pending === current) pending = null
  }
}

async function loadForServer(server) {
  let config
  try {
    config = await getStripeConfig()
  } catch (error) {
    if (error.response?.status === 404) return null
    throw error
  }
  if (!config?.publishable_key || server !== getConfiguredServerUrl()) return null
  const { loadStripe } = await import('@stripe/stripe-js/pure')
  return server === getConfiguredServerUrl() ? loadStripe(config.publishable_key) : null
}
