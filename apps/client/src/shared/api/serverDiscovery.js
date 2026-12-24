import axios from 'axios'

// Probe only the current web origin. Do not send the selected server's credentials.
// A JSON error also identifies the API. A SPA fallback page does not.
export async function hasLocalServer() {
  try {
    const { headers } = await axios.get(new URL('/api/auth/status', window.location.origin).href, {
      timeout: 3000,
      headers: { Accept: 'application/json' },
      validateStatus: () => true,
    })
    return Boolean(headers?.['content-type']?.includes('application/json'))
  } catch {
    return false
  }
}
