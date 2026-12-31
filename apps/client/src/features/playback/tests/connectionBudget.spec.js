import { expect, it } from 'vitest'
import { connectionBudget } from '../connectionBudget'

const server = 'https://home.test/streamarr/'
function sample(overrides = {}) {
  return {
    name: server + 'api/stream/session/part.ts?token=sample',
    transferSize: 1_000_300,
    encodedBodySize: 1_000_000,
    responseStart: 200_000,
    responseEnd: 201_000,
    ...overrides,
  }
}
function estimate(...entries) {
  return connectionBudget(server, { now: () => 202_000, getEntriesByType: () => entries })
}

it('waits for three recent local network transfers before estimating throughput', () => {
  expect(connectionBudget(server, {})).toBeUndefined()
  expect(
    estimate(
      sample(),
      sample(),
      sample({ transferSize: 0 }),
      sample({ transferSize: 300 }),
      sample({ responseStart: 0 }),
      sample({ responseEnd: 0 }),
      sample({ responseStatus: 503 }),
      sample({ responseStart: 100, responseEnd: 1100 }),
      sample({ encodedBodySize: 9000 }),
      sample({ name: 'https://home.test/other/api/stream/file' }),
      sample({ name: 'https://home.test.external.test/streamarr/api/stream/file' }),
      sample({ name: server + 'api/media/poster' }),
    ),
  ).toBeUndefined()
})

it('uses recent samples, ignoring outliers and previous networks', () => {
  const slow = sample({ responseStart: 190_000 })
  const fast = sample({ responseStart: 200_990 })
  const asset = sample({ name: server + 'assets/app.js' })
  expect(estimate(slow, asset, fast)).toBe(6_400_000)
  expect(estimate(...Array(9).fill(slow), ...Array(7).fill(asset))).toBe(6_400_000)
})
