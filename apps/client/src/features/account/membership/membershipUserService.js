import { api } from 'src/shared/api/client'

export async function redeemVoucher(code) {
  const response = await api.post('/api/vouchers/redeem', { code })
  return response.data
}

export async function createSetupIntent() {
  const response = await api.post('/api/subscriptions/setup-intent')
  return response.data
}

export async function getSubscription() {
  const { data } = await api.get('/api/subscriptions/my-subscription')
  return data
}

export async function getInvoices() {
  const { data } = await api.get('/api/subscriptions/invoices')
  return data
}

export async function getPaymentMethods() {
  try {
    const { data } = await api.get('/api/subscriptions/payment-methods')
    return data
  } catch (error) {
    // Payments are optional on self-hosted servers.
    if ([402, 501, 503].includes(error?.response?.status)) return []
    throw error
  }
}

/** Subscribe to a package; resolves with the new subscription or throws. */
export async function subscribe(packageId) {
  const { data } = await api.post('/api/subscriptions/subscribe', {
    package_id: packageId,
  })
  return data
}

/** Cancel the active subscription; safe to call when nothing is active. */
export async function cancelActive() {
  try {
    await api.post('/api/subscriptions/cancel')
  } catch (err) {
    // 404 = no active sub, that's fine for the change-plan flow.
    if (err?.response?.status !== 404) throw err
  }
}
