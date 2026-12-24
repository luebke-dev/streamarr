import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import { expect, it, vi } from 'vitest'
import { useGameSessionContext } from 'src/features/gaming/sessions/useGameSessionContext'
import { companionForSession, publishGameContext } from 'src/features/gaming/sessions/gameSessions'

vi.mock('src/features/gaming/sessions/gameSessions', () => ({
  publishGameContext: vi.fn(),
  companionForSession: vi.fn(),
}))

it('ignores stale replies, restores once and serializes device commands with the leave report', async () => {
  vi.useFakeTimers()
  const id = ref('old')
  const onDisconnect = vi.fn()
  const restore = vi.fn()
  const state = { devices: { owner: 'here', clients: { here: {} } } }
  let finish, context
  publishGameContext
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    .mockResolvedValue(state)
  companionForSession.mockResolvedValue({ position: 15 })
  const wrapper = mount({
    setup() {
      context = useGameSessionContext({
        localPlayer: { id: 'here' },
        sessionId: () => id.value,
        active: () => true,
        stats: ref({}),
        gameVideo: ref({ restore }),
        exiting: ref(false),
        account: () => 'user',
        attached: () => true,
        onDisconnect,
        onOwnershipChange: vi.fn(),
      })
      return () => null
    },
  })
  try {
    await vi.advanceTimersByTimeAsync(5000)
    expect(publishGameContext).toHaveBeenCalledOnce()
    id.value = 'new'
    finish({ devices: { owner: 'other', clients: { here: { disconnect: true } } } })
    await flushPromises()
    expect(onDisconnect).not.toHaveBeenCalled()
    expect(restore).toHaveBeenCalledOnce()
    expect(companionForSession).toHaveBeenCalledWith('new', true)
    expect(publishGameContext).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(2500)
    await Promise.all([context.deviceCommand('disconnect', 'other'), context.flushContext()])
    expect(publishGameContext.mock.calls.map((call) => call[3].action)).toEqual([
      'join',
      'join',
      'pulse',
      'disconnect',
      'leave',
    ])
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})

it.each([
  ['here', 'first', 1],
  ['here', 'next', 0],
  ['other', 'first', 0],
])(
  'only stops the matching companion on the listening device (%s, %s)',
  async (owner, playing, count) => {
    const close = vi.fn()
    const onDisconnect = vi.fn()
    const snapshot = vi
      .fn()
      .mockReturnValueOnce({ playback_id: 'first' })
      .mockReturnValue({ playback_id: playing })
    publishGameContext.mockResolvedValue({
      devices: { owner, clients: { here: {}, other: {} }, stop_playback_id: 'first' },
    })
    const wrapper = mount({
      setup() {
        useGameSessionContext({
          localPlayer: { id: 'here' },
          sessionId: () => 'game',
          active: () => true,
          stats: ref({}),
          gameVideo: ref({ close, snapshot }),
          exiting: ref(false),
          account: () => 'user',
          attached: () => false,
          onDisconnect,
          onOwnershipChange: vi.fn(),
        })
        return () => null
      },
    })
    try {
      await flushPromises()
      // Ownership transfer independently closes the previous local player.
      expect(close).toHaveBeenCalledTimes(owner === 'other' ? 1 : count)
      expect(onDisconnect).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  },
)
