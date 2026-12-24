import { it, expect, vi, afterEach } from 'vitest'
import { gameLensGesture } from 'src/features/gaming/overlays/useGameLens'

afterEach(() => vi.useRealTimers())
function setup() {
  vi.useFakeTimers()
  const draw = vi.fn(),
    hide = vi.fn(),
    claim = vi.fn()
  const { handle, reset } = gameLensGesture(draw, hide, claim)
  const point = (type, x = 50, id = 1, surface = true) =>
    handle(
      {
        type,
        clientX: x,
        clientY: 75,
        pointerId: id,
        pointerType: 'touch',
        currentTarget: { setPointerCapture: vi.fn() },
      },
      surface,
    )
  return { draw, hide, claim, point, reset }
}
it('claims only a held finger, follows it and dismisses on release', () => {
  const { draw, hide, claim, point } = setup()
  point('pointerdown')
  vi.advanceTimersByTime(449)
  expect(draw).not.toHaveBeenCalled()
  vi.advanceTimersByTime(1)
  expect(claim).toHaveBeenCalledWith(1)
  expect(draw).toHaveBeenCalledWith(50, 75, false)
  expect(point('pointermove', 70, 2)).toBe(false)
  expect(point('pointermove', 85)).toBe(true)
  vi.advanceTimersByTime(50)
  expect(draw).toHaveBeenLastCalledWith(85, 75, false)
  expect(point('pointerup')).toBe(true)
  expect(hide).toHaveBeenCalledOnce()
  expect(vi.getTimerCount()).toBe(0)
})
it('skips controls, taps and swipes and clears the lens when input resets', () => {
  const { draw, hide, point, reset } = setup()
  point('pointerdown', 30, 1, false)
  vi.advanceTimersByTime(500)
  point('pointerdown')
  point('pointerup')
  point('pointerdown')
  point('pointermove', 53)
  vi.advanceTimersByTime(500)
  expect(draw).not.toHaveBeenCalled()
  point('pointerdown')
  vi.advanceTimersByTime(500)
  reset()
  expect(hide).toHaveBeenCalledOnce()
  expect(vi.getTimerCount()).toBe(0)
})
