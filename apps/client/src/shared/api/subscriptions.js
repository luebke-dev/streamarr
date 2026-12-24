import { api } from 'src/shared/api/client'

export async function getPackages(params = {}) {
  const response = await api.get('/api/subscriptions/packages', { params })
  return response.data
}

export async function getStripeConfig() {
  const response = await api.get('/api/subscriptions/stripe-config')
  return response.data
}
