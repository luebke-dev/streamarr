import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { waitForRunner } from '../waitForRunner'

const pending = { status: 'preparing_runner' }
const ready = { session_id: 'started' }

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

it('only polls while no stream was reserved and hides the spinner after launch', async () => {
  const request = vi
    .fn()
    .mockResolvedValueOnce(pending)
    .mockResolvedValueOnce(pending)
    .mockResolvedValue(ready)
  const wait = vi.fn()
  const result = waitForRunner(request, () => false, wait)
  await vi.advanceTimersByTimeAsync(6999)
  expect(request).toHaveBeenCalledTimes(1)
  expect(wait).toHaveBeenCalledWith(true)
  await vi.advanceTimersByTimeAsync(7001)
  expect(await result).toEqual(ready)
  expect(request).toHaveBeenCalledTimes(3)
  expect(wait.mock.calls).toEqual([[true], [false]])
})

it('never replays a timed out or otherwise ambiguous launch', async () => {
  const request = vi.fn().mockRejectedValue(new Error('connection lost'))
  await expect(waitForRunner(request, () => false, vi.fn())).rejects.toThrow('connection lost')
  await vi.runAllTimersAsync()
  expect(request).toHaveBeenCalledTimes(1)
  const started = vi.fn().mockResolvedValue({ status: 'starting' })
  expect(await waitForRunner(started, () => false, vi.fn())).toEqual({ status: 'starting' })
  expect(started).toHaveBeenCalledTimes(1)
})

it('cancels retries when navigating away', async () => {
  const request = vi.fn().mockResolvedValue(pending)
  let stale = false
  const result = waitForRunner(request, () => stale, vi.fn())
  await vi.advanceTimersByTimeAsync(100)
  stale = true
  await vi.runAllTimersAsync()
  expect(await result).toBeNull()
  expect(request).toHaveBeenCalledTimes(1)
})

it('stops polling if the server never finishes preparing a package', async () => {
  const request = vi.fn().mockResolvedValue(pending)
  const wait = vi.fn()
  const timeout = expect(waitForRunner(request, () => false, wait)).rejects.toMatchObject({
    code: 'RUNNER_TIMEOUT',
  })
  await vi.runAllTimersAsync()
  await timeout
  expect(request.mock.calls.length).toBeLessThan(140)
  expect(wait).toHaveBeenLastCalledWith(false)
})
