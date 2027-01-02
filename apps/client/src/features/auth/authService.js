import { api } from 'src/shared/api/client'

export async function validateInvite(token) {
  const response = await api.post('/api/invites/validate', { token })
  return response.data
}

export async function registerAccount(payload, inviteToken) {
  const response =
    inviteToken === undefined
      ? await api.post('/api/auth/register/open', payload)
      : await api.post('/api/auth/register', { ...payload, invite_token: inviteToken })
  return response.data
}

// Public, enumeration-safe resend of the email-verification link.
export async function resendVerification(email) {
  const response = await api.post('/api/auth/resend-verification', { email })
  return response.data
}

export async function forgotPassword(email) {
  const response = await api.post('/api/auth/forgot-password', { email })
  return response.data
}

export async function resetPassword(payload) {
  const response = await api.post('/api/auth/reset-password', payload)
  return response.data
}

export async function verifyEmail(token) {
  const response = await api.post('/api/auth/verify-email', { token })
  return response.data
}

export async function getInstallStatus() {
  const response = await api.get('/api/install/status')
  if (typeof response.data?.installed !== 'boolean') throw new Error('Invalid installation status')
  return response.data
}

function setupHeaders(key) {
  return key ? { headers: { 'X-Streamarr-Setup-Key': key } } : {}
}

export async function setupInstall(payload, key) {
  const response = await api.post('/api/install/setup', payload, setupHeaders(key))
  if (response.data?.success !== true) throw new Error('Invalid setup response')
  return response.data
}

export async function getInstallWizard(key) {
  return (await api.get('/api/install/wizard', setupHeaders(key))).data
}

export async function completeInstallWizard() {
  return api.post('/api/install/wizard/complete')
}
