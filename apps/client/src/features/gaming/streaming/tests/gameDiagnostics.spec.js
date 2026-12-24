import { afterEach, expect, it, vi } from 'vitest'
import { gameStartRate } from 'src/features/gaming/sessions/gamePreferences'
import {
  counterDelay,
  gameTransport,
  probeRelay,
  relayProjection,
} from 'src/features/gaming/streaming/gameDiagnostics'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('classifies the selected pair, including a relay on the server side only', () => {
  const report = new Map([
    ['transport', { type: 'transport', selectedCandidatePairId: 'active' }],
    [
      'active',
      {
        type: 'candidate-pair',
        state: 'succeeded',
        localCandidateId: 'local',
        remoteCandidateId: 'remote',
        currentRoundTripTime: 0.035,
      },
    ],
    [
      'other',
      { type: 'candidate-pair', state: 'succeeded', nominated: true, currentRoundTripTime: 0.5 },
    ],
    ['local', { candidateType: 'host' }],
    ['remote', { candidateType: 'relay' }],
    ['audio', { type: 'inbound-rtp', bytesReceived: 200 }],
    ['video', { type: 'inbound-rtp', bytesReceived: 800 }],
  ])
  expect(gameTransport(report, 20)).toMatchObject({ route: 'turn', rtt: 35, payload: 1000 })
  report.get('active').currentRoundTripTime = 0
  expect(gameTransport(report, 0.7).rtt).toBe(0.7)
  expect(gameTransport(report).rtt).toBe(0)
  report.set('remote', { candidateType: 'srflx' })
  expect(gameTransport(report).route).toBe('direct')
  report.delete('local')
  expect(gameTransport(report).route).toBeNull()
})

it('projects only the current measured UTC month and handles leap days', () => {
  const usage = { collecting: true, months: [{ month: '2024-02', updated: 1, bytes: 1000 }] }
  const at = Date.parse('2024-02-11T00:00:00Z')
  expect(relayProjection(usage, at)).toBe(2900)
  expect(relayProjection(usage, Date.parse('2024-03-01T00:00:00Z'))).toBeNull()
  expect(relayProjection({ ...usage, collecting: false }, at)).toBeNull()
  expect(relayProjection(usage, Date.parse('2024-02-01T00:05:00Z'))).toBeNull()
})

it.each([true, false])('closes the probe after success or timeout (%s)', async (success) => {
  vi.useFakeTimers()
  const close = vi.fn()
  vi.stubGlobal(
    'RTCPeerConnection',
    class {
      close = close
      createDataChannel() {}
      async createOffer() {
        return {}
      }
      async setLocalDescription() {
        this.onicecandidate({ candidate: { type: 'host' } })
        if (success) this.onicecandidate({ candidate: { type: 'relay' } })
      }
    },
  )
  const result = probeRelay([{ urls: 'turn:example.org:3478' }])
  await vi.advanceTimersByTimeAsync(2600)
  expect(await result).toBe(success)
  expect(close).toHaveBeenCalledOnce()
})

it('seeds the rate from the local network and respects Link', () => {
  expect([2412, 5180, 6115].map((frequency) => gameStartRate({ frequency }))).toEqual([15, 35, 50])
  expect(gameStartRate({ ethernet: true })).toBe(60)
  expect(gameStartRate({ frequency: 6115 }, true)).toBe(8)
  expect(gameStartRate({ network: 'cellular' })).toBe(8)
  expect(gameStartRate({})).toBeUndefined()
})

it('computes jitter delay over the last interval and skips resets', () => {
  const prev = { time: 10, count: 100 }
  expect(counterDelay({ time: 10.12, count: 110 }, prev, 'time', 'count')).toBe(12)
  expect(counterDelay({ time: 1, count: 1 }, prev, 'time', 'count')).toBeNull()
  expect(counterDelay(prev, undefined, 'time', 'count')).toBeNull()
})
