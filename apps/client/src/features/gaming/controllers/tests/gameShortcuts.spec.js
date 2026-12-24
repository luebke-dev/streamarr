import { it, expect, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'
import { useGameShortcuts } from 'src/features/gaming/controllers/useGameShortcuts'
import { resolveShortcuts, assignShortcut } from 'src/features/gaming/controllers/gameShortcuts'
import {
  broadcastConstraints,
  playFacecam,
  selectBroadcastInput,
} from 'src/features/gaming/broadcast/broadcastInputs'
it('swaps occupied shortcuts and keeps all desktop actions reachable', () => {
  const first = assignShortcut({}, 'controls', 'KeyP')
  const second = assignShortcut(first, 'picker', 'PageDown')
  const { bindings, byCode: map } = resolveShortcuts(second)
  expect(map.KeyP).toBe('controls')
  expect(map.PageDown).toBe('picker')
  expect(map.KeyM).toBe('next')
  expect(bindings).toEqual(second)
  expect(new Set(Object.values(map)).size).toBe(17)
  expect(assignShortcut(second, 'unknown', 'KeyM')).toEqual(second)
  expect(assignShortcut(second, 'controls', 'F11')).toEqual(second)
  expect(resolveShortcuts({ controls: 'F11' })).toEqual(resolveShortcuts({}))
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
  expect(broadcastConstraints('facecam').video.frameRate).toEqual({ ideal: 15 })
  selectBroadcastInput('mic', '')
  expect(broadcastConstraints('mic').audio).not.toHaveProperty('deviceId')
  localStorage.clear()
})

it('plays detached video without WebKit suspension and refuses audio tracks', async () => {
  const stream = { getAudioTracks: () => [] }
  const video = { muted: true, play: () => Promise.resolve() }
  expect(() => playFacecam(video, { getAudioTracks: () => [{}] })).toThrow()
  expect(video.srcObject).toBeUndefined()
  await playFacecam(video, stream)
  expect(video).toMatchObject({ muted: false, playsInline: true, srcObject: stream })
})

it('toggles the embedded game toolbar once per Ctrl+Alt+Shift+M press', () => {
  const toggleMouseCapture = vi.fn()
  const wrapper = mount({
    setup() {
      useGameShortcuts({
        desktop: true,
        shortcuts: resolveShortcuts({}).byCode,
        embedded: ref(true),
        toolbarVisible: ref(false),
        editing: ref(false),
        gameDialog: ref(null),
        gameVideo: ref({ visible: false }),
        toggleMouseCapture,
      })
      return () => null
    },
  })
  try {
    const press = (options = {}) =>
      window.dispatchEvent(
        new KeyboardEvent('keydown', {
          code: 'KeyM',
          key: 'M',
          altKey: true,
          ctrlKey: true,
          shiftKey: true,
          cancelable: true,
          ...options,
        }),
      )
    expect(press({ shiftKey: false })).toBe(true)
    expect(press()).toBe(false)
    press({ repeat: true })
    expect(toggleMouseCapture).toHaveBeenCalledTimes(1)
    press({ code: 'Unidentified' })
    expect(toggleMouseCapture).toHaveBeenCalledTimes(2)
  } finally {
    wrapper.unmount()
  }
})
