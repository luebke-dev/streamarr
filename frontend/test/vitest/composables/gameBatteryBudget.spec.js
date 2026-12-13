import { it, expect } from 'vitest'
import { gameBatteryBudget, gameLimits } from 'src/utils/gamePreferences'

it('estimates remaining play time and reserves 5% without changing the saved profile', () => {
  const update = gameBatteryBudget()
  const profile = { fps: 120, bitrate: 40, energySaver: true }
  let budget
  for (let second = 0; second <= 60; second++) {
    budget = update({ phone: 50, chargeUah: 2460000 - second * 400 }, 100, second * 1000)
    if (second < 60) expect(budget.minutes).toBeUndefined()
  }
  expect(budget).toEqual({ minutes: 102, remaining: 99, constrained: true })
  expect(gameLimits(profile, budget)).toMatchObject({ fps: 30, bitrate: 8 })
  expect(gameLimits({ ...profile, energySaver: false }, budget).fps).toBe(120)
  const shorter = update({ phone: 50 }, 30, 61000)
  expect(shorter).toMatchObject({ remaining: 30, constrained: false })
  expect(gameLimits(profile, shorter).fps).toBe(120)
  expect(update({ phone: 50, charging: true }, 100, 62000).minutes).toBeUndefined()
  expect(update({ phone: 50 }, 100, 63000).constrained).toBe(false)
})

it('falls back to percentage data and excludes time spent suspended', () => {
  const update = gameBatteryBudget()
  for (let second = 0; second < 120; second++) update({ phone: 80 }, 120, second * 1000)
  expect(update({ phone: 78 }, 120, 120000)).toEqual({
    minutes: 78,
    remaining: 118,
    constrained: true,
  })
  expect(update({ phone: 76 }, 120, 300000)).toEqual({
    minutes: undefined,
    remaining: 118,
    constrained: false,
  })
})
