import { it, expect } from 'vitest'
import { gameShortcuts, shortcutMap, assignShortcut } from 'src/utils/gameShortcuts'
import { broadcastConstraints, selectBroadcastInput } from 'src/utils/broadcastInputs'
it('swaps occupied shortcuts and keeps all desktop actions reachable', () => {
  const first = assignShortcut({}, 'controls', 'KeyP')
  const second = assignShortcut(first, 'picker', 'PageDown')
  const map = shortcutMap(second)
  expect(map.KeyP).toBe('controls')
  expect(map.PageDown).toBe('picker')
  expect(map.KeyM).toBe('next')
  expect(new Set(Object.values(map)).size).toBe(gameShortcuts.length)
  expect(shortcutMap({ controls: 'F11' })).toEqual(shortcutMap({}))
})
it('uses only the selected source and never opens a microphone for facecam', () => {
  localStorage.clear()
  selectBroadcastInput('mic', 'one')
  selectBroadcastInput('facecam', 'two')
  expect(broadcastConstraints('mic')).toMatchObject({
    audio: { deviceId: { exact: 'one' } },
    video: false,
  })
  expect(broadcastConstraints('facecam')).toMatchObject({
    video: { deviceId: { exact: 'two' } },
    audio: false,
  })
  selectBroadcastInput('mic', '')
  expect(broadcastConstraints('mic').audio).not.toHaveProperty('deviceId')
  localStorage.clear()
})
