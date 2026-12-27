// A 202 preparation response guarantees that no stream was reserved. Never
// replay a POST after a timeout, a transport error or an ambiguous launch.
export async function waitForRunner(request, stale, onWait) {
  let result = await request()
  if (result?.status !== 'preparing_runner') return result
  const deadline = Date.now() + 16 * 60 * 1000
  if (stale()) return null
  onWait(true)
  try {
    do {
      await new Promise((resolve) => setTimeout(resolve, 7000))
      if (stale()) return null
      if (Date.now() >= deadline) {
        const error = new Error('Runner preparation timed out')
        error.code = 'RUNNER_TIMEOUT'
        throw error
      }
      result = await request()
    } while (result?.status === 'preparing_runner' && !stale())
    return result
  } finally {
    if (!stale()) onWait(false)
  }
}
