import { mount, flushPromises } from '@vue/test-utils'
import { it, expect, vi } from 'vitest'
import TwitchButton from 'src/features/gaming/broadcast/TwitchButton.vue'
import { chatLines, normalizeChannel } from 'src/features/gaming/broadcast/twitchChat'
const command = vi.hoisted(() => vi.fn(async (_, action) => (action === 'start' ? 'live' : 'off')))
vi.mock('src/features/gaming/sessions/coordinatorService', () => ({
  twitchAccount: vi.fn(async () => ({ configured: true })),
  twitchChannel: vi.fn(),
  twitchCommand: command,
}))
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key) => key }) }))
it('keeps sending separate from opening the dock and reading chat', async () => {
  const dock = document.createElement('div')
  const screen = document.createElement('div')
  const close = vi.fn()
  const send = vi.fn()
  const ws = { close, send, readyState: 1 }
  vi.stubGlobal(
    'WebSocket',
    class {
      constructor() {
        return ws
      }
    },
  )
  const view = mount(TwitchButton, { props: { sessionId: 'game', dock, screen, userId: 'reader' } })
  try {
    await flushPromises()
    await view.get('button').trigger('click')
    expect(command.mock.calls).toEqual([['game', 'status']])
    const click = async (label) => {
      dock.querySelector('[aria-label="twitch.' + label + '"]').click()
      await flushPromises()
    }
    await click('showChat')
    const input = dock.querySelector('input')
    input.value = 'Example'
    input.dispatchEvent(new Event('input'))
    dock.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }))
    await flushPromises()
    ws.onopen()
    ws.onmessage({
      data: ':tmi.twitch.tv 001 guest :Welcome\r\n@id=a :reader!reader PRIVMSG #example :Hi there\r\n',
    })
    await flushPromises()
    expect(send).toHaveBeenCalledWith('JOIN #example')
    expect(screen.textContent).toContain('Hi there')
    await view.get('button').trigger('click')
    expect(dock.textContent).toBe('')
    expect(screen.textContent).toContain('Hi there')
    expect(command).toHaveBeenCalledTimes(1)
    await view.get('button').trigger('click')
    await click('start')
    await click('stop')
    expect(dock.textContent).toBe('')
    await view.get('button').trigger('click')
    expect(command.mock.calls.slice(-2)).toEqual([
      ['game', 'start'],
      ['game', 'stop'],
    ])
    await click('showChat')
    expect(close).toHaveBeenCalledOnce()
    expect(screen.textContent).toBe('')
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
    localStorage.clear()
  }
})
it('bounds chat, isolates channels and removes moderated messages', () => {
  expect(normalizeChannel('foo\r\nJOIN #other')).toBe('')
  let lines = []
  for (let n = 0; n < 8; n++)
    lines = chatLines(lines, '@id=' + n + ' :name!user PRIVMSG #one :hi', 'one')
  expect(lines.length).toBe(5)
  expect(chatLines(lines, ':m CLEARCHAT #two', 'one')).toBe(lines)
  expect(chatLines(lines, '@target-msg-id=4 :m CLEARMSG #one :hi', 'one')).toHaveLength(4)
  expect(chatLines(lines, ':m CLEARCHAT #one :name', 'one')).toEqual([])
})

it('uses the linked channel and distinguishes a zero viewer live stream from an unconfirmed upload', async () => {
  const { twitchAccount, twitchChannel } =
    await import('src/features/gaming/sessions/coordinatorService')
  twitchAccount.mockResolvedValueOnce({ configured: true, linked: true, login: 'channel' })
  twitchChannel.mockResolvedValue({ title: 'Game title', category: 'Category', viewers: 0 })
  command.mockResolvedValueOnce('live')
  const dock = document.createElement('div')
  const screen = document.createElement('div')
  vi.stubGlobal(
    'WebSocket',
    class {
      close() {}
    },
  )
  const view = mount(TwitchButton, { props: { sessionId: 'game', dock, screen, userId: 'linked' } })
  try {
    await flushPromises()
    expect(dock.textContent).toContain('LIVE')
    expect(view.get('button').attributes('aria-expanded')).toBe('true')
    await view.get('button').trigger('click')
    await flushPromises()
    expect(dock.textContent).toContain('LIVE')
    expect(dock.textContent).not.toContain('Game title')
    expect(dock.textContent).not.toContain('Category')
    expect(dock.querySelectorAll('button')).toHaveLength(2)
    expect(dock.querySelector('.mdi-eye-outline')).toBeNull()
    dock.querySelector('[aria-label="twitch.showChat"]').click()
    await flushPromises()
    expect(screen.textContent).toContain('#channel')
    expect(dock.querySelector('input')).toBeNull()
    await view.setProps({ toolbarVisible: false })
    expect(dock.textContent).toBe('')
    expect(screen.textContent).toContain('#channel')
    await view.setProps({ toolbarVisible: true })
    await flushPromises()
    expect(dock.textContent).toContain('LIVE')
    expect(command.mock.calls.at(-1)).toEqual(['game', 'status'])
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it.each([8, 3, 30])(
  'expires messages individually after %i seconds and keeps listening',
  async (seconds) => {
    const { default: TwitchChat } = await import('src/features/gaming/broadcast/TwitchChat.vue')
    const { saveTwitchChatSeconds } = await import('src/features/gaming/sessions/gamePreferences')
    if (seconds !== 8) saveTwitchChatSeconds('user', seconds)
    vi.useFakeTimers()
    const ws = { readyState: 1, close: vi.fn(), send: vi.fn() }
    vi.stubGlobal(
      'WebSocket',
      class {
        constructor() {
          return ws
        }
      },
    )
    const view = mount(TwitchChat, { props: { channel: 'test', userId: 'user' } })
    const send = (id) =>
      ws.onmessage({ data: '@id=' + id + ' :viewer!viewer PRIVMSG #test :msg' + id + '\r\n' })
    try {
      ws.onmessage({ data: ':tmi.twitch.tv ROOMSTATE #test\r\n' })
      await vi.advanceTimersByTimeAsync(2000)
      expect(view.find('aside').exists()).toBe(false)
      send(1)
      await vi.advanceTimersByTimeAsync(1000)
      send(2)
      await vi.advanceTimersByTimeAsync(seconds * 1000 - 1001)
      expect(view.text()).toContain('msg1')
      await vi.advanceTimersByTimeAsync(1)
      expect(view.text()).not.toContain('msg1')
      expect(view.text()).toContain('msg2')
      await vi.advanceTimersByTimeAsync(1000)
      expect(view.find('aside').exists()).toBe(false)
      expect(ws.close).not.toHaveBeenCalled()
      send(3)
      await vi.advanceTimersByTimeAsync(1)
      expect(view.text()).toContain('msg3')
    } finally {
      view.unmount()
      vi.useRealTimers()
      vi.unstubAllGlobals()
      localStorage.clear()
    }
  },
)

it('joins the linked chat once per broadcast and respects manual hiding', async () => {
  const { saveTwitchOptions } = await import('src/features/gaming/sessions/gamePreferences')
  const { twitchAccount } = await import('src/features/gaming/sessions/coordinatorService')
  saveTwitchOptions('auto', { autoChat: true })
  twitchAccount.mockResolvedValueOnce({ configured: true, login: 'example' })
  const dock = document.createElement('div')
  const view = mount(TwitchButton, { props: { sessionId: 'auto', userId: 'auto', dock } })
  const chat = () => dock.querySelector('[aria-label="twitch.showChat"]')
  const click = async (label) => {
    dock.querySelector('[aria-label="twitch.' + label + '"]').click()
    await flushPromises()
  }
  try {
    await flushPromises()
    await view.get('button').trigger('click')
    expect(chat().getAttribute('aria-pressed')).toBe('false')
    await click('start')
    expect(chat().getAttribute('aria-pressed')).toBe('true')
    await click('showChat')
    await view.setProps({ toolbarVisible: false })
    await view.setProps({ toolbarVisible: true })
    expect(chat().getAttribute('aria-pressed')).toBe('false')
    await click('stop')
    await view.get('button').trigger('click')
    await click('start')
    expect(chat().getAttribute('aria-pressed')).toBe('true')
  } finally {
    view.unmount()
    localStorage.clear()
  }
})

it('uses the Twitch start time after rejoining and clears the duration when stopped', async () => {
  const { twitchAccount, twitchChannel } =
    await import('src/features/gaming/sessions/coordinatorService')
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-12-13T14:59:59Z'))
  twitchAccount.mockResolvedValueOnce({ configured: true, linked: true, login: 'example' })
  twitchChannel.mockResolvedValue({ viewers: 0, started_at: '2026-12-13T14:00:00Z' })
  command.mockResolvedValueOnce('live')
  const dock = document.createElement('div')
  const view = mount(TwitchButton, { props: { sessionId: 'running', dock } })
  try {
    await flushPromises()
    expect(dock.querySelector('.broadcast-time').textContent).toBe('0:59:59')
    await vi.advanceTimersByTimeAsync(1000)
    expect(dock.textContent).toContain('1:00:00')
    dock.querySelector('[aria-label="twitch.stop"]').click()
    await flushPromises()
    expect(dock.querySelector('.broadcast-time')).toBeNull()
  } finally {
    view.unmount()
    vi.useRealTimers()
  }
})

it('shows server upload time while Twitch has no channel timing', async () => {
  const { twitchAccount, twitchChannel } =
    await import('src/features/gaming/sessions/coordinatorService')
  twitchAccount.mockResolvedValueOnce({ configured: true, linked: true, login: 'example' })
  twitchChannel.mockResolvedValueOnce({ viewers: null, started_at: null })
  command.mockResolvedValueOnce({ status: 'live', elapsed_seconds: 3672 })
  const dock = document.createElement('div')
  const view = mount(TwitchButton, { props: { sessionId: 'running', dock } })
  try {
    await flushPromises()
    expect(dock.querySelector('.broadcast-time').textContent).toBe('1:01:12')
  } finally {
    view.unmount()
  }
})

it('uses ContentCreatorr for the combined private overlay without connecting to Twitch IRC', async () => {
  const { twitchAccount, twitchChannel } =
    await import('src/features/gaming/sessions/coordinatorService')
  twitchAccount.mockResolvedValueOnce({ configured: true, relay: true, login: 'ContentCreatorr' })
  twitchChannel
    .mockResolvedValueOnce({ viewers: 17, viewers_partial: true })
    .mockResolvedValueOnce({
      chat: [
        { platform: 'youtube', id: 'm1', name: 'Viewer', text: 'Hallo', age: 1 },
        { platform: 'twitch', id: 'm2', name: 'Guest', text: 'Abgelaufen', age: 50 },
      ],
    })
  command.mockResolvedValueOnce({ status: 'live', elapsed_seconds: 90 })
  const dock = document.createElement('div')
  const screen = document.createElement('div')
  const view = mount(TwitchButton, { props: { sessionId: 'running', dock, screen } })
  try {
    await flushPromises()
    expect(view.vm.viewers).toBe(17)
    expect(view.vm.partial).toBe(true)
    expect(view.get('button').attributes('aria-label')).toContain('ContentCreatorr')
    dock.querySelector('[aria-label="twitch.showChat"]').click()
    await flushPromises()
    expect(screen.textContent).toContain('youtube · Viewer')
    expect(screen.textContent).toContain('Hallo')
    expect(screen.textContent).not.toContain('Abgelaufen')
  } finally {
    view.unmount()
  }
})

it('edits the current studio event while keeping titles out of the bar', async () => {
  const { twitchAccount, twitchChannel } =
    await import('src/features/gaming/sessions/coordinatorService')
  twitchAccount.mockResolvedValueOnce({ configured: true, relay: true, login: 'ContentCreatorr' })
  const game_metadata = { title: 'Private draft', category: 'Game', tags: ['Gaming'] }
  twitchChannel.mockResolvedValueOnce({ game_metadata, meters: { master: 0.4 } })
  command.mockResolvedValueOnce({ status: 'live' })
  const dock = document.createElement('div')
  const view = mount(TwitchButton, { props: { sessionId: 'running', dock } })
  try {
    await flushPromises()
    expect(dock.textContent).not.toContain('Private draft')
    expect(dock.querySelectorAll('meter')).toHaveLength(3)
    expect(dock.querySelectorAll('meter')[2].value).toBe(0.4)
    view.vm.editBroadcast()
    view.vm.editor.tags = 'Gaming, PvP, Gaming'
    view.vm.studioSnapshot({ game_metadata })
    await view.vm.saveBroadcast()
    expect(command).toHaveBeenLastCalledWith('running', 'metadata', {
      ...game_metadata,
      tags: ['Gaming', 'PvP'],
    })
    expect(view.vm.editingBroadcast).toBe(false)
  } finally {
    view.unmount()
  }
})
