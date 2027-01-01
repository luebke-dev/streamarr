import { mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('src/shared/api/client', () => ({
  api: {
    get: vi.fn(),
  },
}))

import { api } from 'src/shared/api/client'
import { useStreamReadiness } from 'src/features/playback/useStreamReadiness'

function mountReadiness(options) {
  let readiness
  const wrapper = mount(
    defineComponent({
      setup() {
        readiness = useStreamReadiness(options)
        return () => null
      },
    }),
  )
  return { readiness, wrapper }
}

describe('useStreamReadiness', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    api.get.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it.each([200, 206])('checks the segment even with a %i playlist', async (status) => {
    const { readiness, wrapper } = mountReadiness()
    api.get.mockResolvedValueOnce({ status }).mockResolvedValueOnce({ status: 206 })

    await expect(readiness.waitForHlsStreamReady('sess-1', 'token-1')).resolves.toBe(true)

    expect(api.get).toHaveBeenNthCalledWith(
      1,
      '/api/stream/sess-1/playlist.m3u8',
      expect.objectContaining({ params: { token: 'token-1' } }),
    )
    expect(api.get).toHaveBeenNthCalledWith(
      2,
      '/api/stream/sess-1/sess-1_000.ts',
      expect.objectContaining({
        params: { token: 'token-1' },
        headers: expect.objectContaining({ Range: 'bytes=0-0' }),
        responseType: 'arraybuffer',
      }),
    )
    wrapper.unmount()
  })

  it('returns false after all polling attempts are exhausted', async () => {
    const { readiness, wrapper } = mountReadiness({ maxAttempts: 2, pollIntervalMs: 100 })
    api.get.mockResolvedValue({ status: 404 })

    const result = readiness.waitForHlsStreamReady('sess-2', 'token-2')
    await vi.advanceTimersByTimeAsync(200)

    await expect(result).resolves.toBe(false)
    expect(api.get).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it('returns false when unmounted while waiting for the next poll', async () => {
    const { readiness, wrapper } = mountReadiness({ maxAttempts: 3, pollIntervalMs: 100 })
    api.get.mockResolvedValue({ status: 404 })

    const result = readiness.waitForHlsStreamReady('sess-3', 'token-3')
    await vi.advanceTimersByTimeAsync(50)
    wrapper.unmount()

    await expect(result).resolves.toBe(false)
  })

  it.each([401, 403, 410])('stops immediately on a permanent %i response', async (status) => {
    const { readiness, wrapper } = mountReadiness()
    api.get.mockResolvedValue({ status })
    await expect(readiness.waitForHlsStreamReady('gone', 'token')).rejects.toMatchObject({
      httpStatus: status,
    })
    expect(vi.getTimerCount()).toBe(0)
    expect(api.get).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('does not retry a rejected segment token', async () => {
    const { readiness, wrapper } = mountReadiness()
    api.get.mockResolvedValueOnce({ status: 200 }).mockResolvedValue({ status: 403 })
    await expect(readiness.waitForHlsStreamReady('gone', 'token')).rejects.toMatchObject({
      httpStatus: 403,
    })
    expect(vi.getTimerCount()).toBe(0)
    expect(api.get).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })

  it.each([200, 404])('ignores a late %i playlist after closing', async (status) => {
    const { readiness, wrapper } = mountReadiness()
    let reply
    api.get
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            reply = resolve
          }),
      )
      .mockResolvedValue({ status })
    const result = readiness.waitForHlsStreamReady('old', 'token')
    wrapper.unmount()
    reply({ status })
    await vi.runAllTimersAsync()
    expect(await result).toBe(false)
    expect(api.get).toHaveBeenCalledTimes(1)
    expect(api.get.mock.calls[0][1].signal.aborted).toBe(true)
  })

  it('cancels the old segment without cancelling the new stream', async () => {
    const { readiness, wrapper } = mountReadiness()
    let reply
    api.get
      .mockResolvedValueOnce({ status: 200 })
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            reply = resolve
          }),
      )
      .mockResolvedValue({ status: 200 })
    const old = readiness.waitForHlsStreamReady('old', 'token')
    await vi.advanceTimersByTimeAsync(0)
    const next = readiness.waitForHlsStreamReady('new', 'other')
    reply({ status: 206 })
    await vi.runAllTimersAsync()
    expect(await old).toBe(false)
    expect(await next).toBe(true)
    expect(api.get.mock.calls[1][1].signal.aborted).toBe(true)
    expect(api.get).toHaveBeenCalledTimes(4)
    wrapper.unmount()
  })

  it('limits total wait even when a transport ignores cancellation', async () => {
    const { readiness, wrapper } = mountReadiness()
    api.get.mockImplementation(() => new Promise(() => {}))
    const result = readiness.waitForHlsStreamReady('slow', 'token')
    const options = api.get.mock.calls[0][1]
    expect(options.timeout).toBeGreaterThan(12000)
    await vi.advanceTimersByTimeAsync(30000)
    expect(options.signal.aborted).toBe(true)
    expect(await result).toBe(false)
    expect(vi.getTimerCount()).toBe(0)
    wrapper.unmount()
  })

  it('retries temporary network, publication and range failures until ready', async () => {
    const { readiness, wrapper } = mountReadiness()
    api.get
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ status: 503 })
      .mockResolvedValueOnce({ status: 200 })
      .mockResolvedValueOnce({ status: 416 })
      .mockResolvedValueOnce({ status: 200 })
      .mockResolvedValueOnce({ status: 206 })
    const result = readiness.waitForHlsStreamReady('slow', 'token')
    await vi.runAllTimersAsync()
    expect(await result).toBe(true)
    expect(api.get).toHaveBeenCalledTimes(6)
    expect(vi.getTimerCount()).toBe(0)
    wrapper.unmount()
  })
})
