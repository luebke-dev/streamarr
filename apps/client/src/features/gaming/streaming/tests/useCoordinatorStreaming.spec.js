import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useCoordinatorStreaming } from 'src/features/gaming/streaming/useCoordinatorStreaming'

// The composable reads window globals during bindInput, so the tests drive it
// through a mounted component the same way GameStreamView does.
function mountStreaming(options) {
  let stream
  const wrapper = mount(
    defineComponent({
      setup() {
        stream = useCoordinatorStreaming(options)
        return () => null
      },
    }),
  )
  return { stream, wrapper }
}

// Minimal stand-ins for the pieces bindInput attaches listeners to. The
// gamepad path only needs sendInput to reach an open data channel.
function makeVideo() {
  return {
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    getBoundingClientRect: () => ({ width: 640, height: 480, top: 0, left: 0 }),
    videoWidth: 640,
    videoHeight: 480,
  }
}

function makePad({ mapping = 'standard', buttons = {}, axes = [0, 0, 0, 0] } = {}) {
  const buttonList = []
  for (let i = 0; i < 17; i++) {
    buttonList.push({ pressed: Boolean(buttons[i]), value: buttons[i] ? 1 : 0 })
  }
  return {
    id: 'Test Pad',
    index: 0,
    mapping,
    connected: true,
    buttons: buttonList,
    axes,
  }
}

describe('useCoordinatorStreaming gamepad', () => {
  beforeEach(() => {
    vi.stubGlobal('navigator', {
      getGamepads: vi.fn(() => []),
    })
    vi.stubGlobal(
      'requestAnimationFrame',
      vi.fn(() => 1),
    )
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    // happy-dom has no WebSocket; sendInput reads WebSocket.OPEN when no data
    // channel is open, so the global must exist for the no-op path to run.
    vi.stubGlobal('WebSocket', { OPEN: 1 })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('exposes controller state that starts disconnected', () => {
    const { stream } = mountStreaming()
    expect(stream.controllerConnected.value).toBe(false)
    expect(stream.controllerName.value).toBe('')
  })

  it('binds and unbinds gamepad listeners', () => {
    const { stream } = mountStreaming()
    const addSpy = vi.spyOn(window, 'addEventListener')
    const removeSpy = vi.spyOn(window, 'removeEventListener')

    stream.bindInput(makeVideo(), null)
    expect(addSpy).toHaveBeenCalledWith('gamepadconnected', expect.any(Function))
    expect(addSpy).toHaveBeenCalledWith('gamepaddisconnected', expect.any(Function))

    stream.unbindInput()
    expect(removeSpy).toHaveBeenCalledWith('gamepadconnected', expect.any(Function))
    expect(removeSpy).toHaveBeenCalledWith('gamepaddisconnected', expect.any(Function))
  })

  it('starts polling when a pad connects and records its name', () => {
    const { stream } = mountStreaming()
    stream.bindInput(makeVideo(), null)

    window.dispatchEvent(Object.assign(new Event('gamepadconnected'), { gamepad: makePad() }))

    expect(stream.controllerConnected.value).toBe(true)
    expect(stream.controllerName.value).toBe('Test Pad')
  })

  it('clears controller state when a pad disconnects', () => {
    const { stream } = mountStreaming()
    stream.bindInput(makeVideo(), null)

    window.dispatchEvent(Object.assign(new Event('gamepadconnected'), { gamepad: makePad() }))
    expect(stream.controllerConnected.value).toBe(true)

    window.dispatchEvent(new Event('gamepaddisconnected'))
    expect(stream.controllerConnected.value).toBe(false)
    expect(stream.controllerName.value).toBe('')
  })

  it('keeps polling even before the stream is up', () => {
    // A pad connected before playback must not kill the poll loop: the loop
    // has to stay scheduled so input works once the stream starts.
    const pads = [makePad()]
    navigator.getGamepads = vi.fn(() => pads)

    const { stream } = mountStreaming()
    stream.bindInput(makeVideo(), null)

    // Each frame run by the stubbed requestAnimationFrame is captured, so the
    // test can drive the loop manually and prove it re-schedules itself.
    const raf = globalThis.requestAnimationFrame
    expect(raf).toHaveBeenCalled()
    const tick = raf.mock.calls[0][0]
    raf.mockClear()

    tick()
    expect(raf).toHaveBeenCalledTimes(1)
    expect(stream.controllerConnected.value).toBe(true)
  })

  it('captures browser Guide and routes the right stick to the controller menu', () => {
    const onPadMenu = vi.fn()
    const { stream, wrapper } = mountStreaming({ onPadMenu })
    stream.streaming.value = true
    stream.bindInput(makeVideo(), null)
    const tick = globalThis.requestAnimationFrame.mock.calls[0][0]
    navigator.getGamepads.mockReturnValue([makePad({ buttons: { 16: true } })])
    tick()
    tick()
    expect(onPadMenu.mock.calls).toEqual([['guide']])
    stream.capturePad(true)
    navigator.getGamepads.mockReturnValue([makePad({ axes: [0, 0, 1, 0] })])
    tick()
    expect(onPadMenu).toHaveBeenLastCalledWith('right')
    wrapper.unmount()
  })

  it('unbind stops the poll loop', () => {
    const { stream } = mountStreaming()
    stream.bindInput(makeVideo(), null)
    stream.unbindInput()
    expect(globalThis.cancelAnimationFrame).toHaveBeenCalled()
  })
  async function connect(pad, options, iceServers) {
    const { stream, wrapper } = mountStreaming(options)
    const messages = []
    const channel = {
      label: 'input',
      readyState: 'open',
      send: (msg) => messages.push(JSON.parse(msg)),
    }
    let socket, peer
    vi.stubGlobal(
      'WebSocket',
      class {
        static OPEN = 1
        readyState = 1
        send = vi.fn()
        close = vi.fn()
        constructor() {
          socket = this
        }
      },
    )
    vi.stubGlobal(
      'RTCPeerConnection',
      class {
        constructor(config) {
          this.ice = config.iceServers
          peer = this
        }
        close = vi.fn()
        setRemoteDescription = vi.fn()
        setLocalDescription = vi.fn()
        createAnswer = vi.fn(async () => ({ sdp: 'answer' }))
      },
    )
    vi.stubGlobal('RTCSessionDescription', class {})
    navigator.getGamepads.mockReturnValue([pad])
    stream.bindInput(makeVideo(), null)
    stream.connectWebSocket(
      'test',
      options?.attached ? 'takeover' : '',
      iceServers,
      'wss://streamarr.test/input',
    )
    socket.onmessage({ data: JSON.stringify({ type: 'offer', sdp: 'test' }) })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    peer.ondatachannel({ channel })
    stream.streaming.value = true
    const tick = () => requestAnimationFrame.mock.calls.at(-1)[0]()
    tick()
    messages.length = 0
    return { messages, pad, wrapper, tick, channel, stream, socket, peer }
  }

  it('uses only the ICE servers specified for an attached private stream', async () => {
    for (const servers of [[], [{ urls: 'turns:relay.test' }]]) {
      const { peer, wrapper } = await connect(makePad(), { attached: true }, servers)
      expect(peer.ice).toEqual(servers)
      wrapper.unmount()
    }
  })

  it('persists four physical seats across a channel change without sending P2 input to P1', async () => {
    const pads = [0, 1, 2, 3].map((i) => ({ ...makePad({ buttons: { [i]: true } }), index: 3 + i }))
    const { peer, stream, wrapper, tick } = await connect(pads[0], { controllers: 4 })
    navigator.getGamepads.mockReturnValue(pads)
    tick()
    const messages = []
    const channel = {
      label: 'input',
      readyState: 'open',
      send: (raw) => messages.push(JSON.parse(raw)),
    }
    peer.ondatachannel({ channel })
    channel.onopen()
    expect(messages.filter((m) => m.pressed)).toEqual([
      { type: 'gamepadbutton', index: 0, pressed: true },
      ...[1, 2, 3].map((player) => ({
        type: 'gamepadbutton',
        index: player,
        player,
        pressed: true,
      })),
    ])
    messages.length = 0
    navigator.getGamepads.mockReturnValue(pads.slice(1).reverse())
    tick()
    expect(messages).toEqual([{ type: 'gamepadbutton', index: 0, pressed: false }])
    expect(stream.controllerConnected.value).toBe(false)
    messages.length = 0
    pads[1].buttons[1] = { pressed: false, value: 0 }
    tick()
    expect(messages).toEqual([{ type: 'gamepadbutton', index: 1, player: 1, pressed: false }])
    wrapper.unmount()
  })

  it('does not forward held player-two buttons after closing the menu', async () => {
    const { messages, stream, wrapper, tick } = await connect(makePad(), { controllers: 2 })
    const other = { ...makePad({ buttons: { 2: true } }), index: 6 }
    navigator.getGamepads.mockReturnValue([makePad(), other])
    tick()
    stream.capturePad(true)
    expect(messages).toContainEqual({ type: 'gamepadbutton', player: 1, index: 2, pressed: false })
    messages.length = 0
    tick()
    stream.capturePad(false)
    tick()
    expect(messages.some((m) => m.pressed)).toBe(false)
    other.buttons[2] = { pressed: false, value: 0 }
    tick()
    other.buttons[2] = { pressed: true, value: 1 }
    tick()
    expect(messages.filter((m) => m.pressed)).toEqual([
      { type: 'gamepadbutton', player: 1, index: 2, pressed: true },
    ])
    wrapper.unmount()
  })

  it('releases the original native key and mapped mouse button when unbinding', () => {
    const nativeInput = vi.fn()
    let swapMouse = true
    const { stream, wrapper } = mountStreaming({ nativeInput, nativeMouse: () => ({ swapMouse }) })
    stream.bindInput(makeVideo(), null)
    stream.key('KeyW', true, true)
    stream.mouseButton(0, true)
    swapMouse = false
    stream.unbindInput()
    expect(nativeInput.mock.calls).toEqual([
      [{ type: 'key', code: 'KeyW', pressed: true }, true],
      [{ type: 'mousebutton', button: 2, pressed: true }],
      [{ type: 'key', code: 'KeyW', pressed: false }, true],
      [{ type: 'mousebutton', button: 2, pressed: false }],
    ])
    wrapper.unmount()
  })

  it('keeps guest keys and pointer input on the device while forwarding the gamepad', async () => {
    const { stream, messages, tick, wrapper, pad } = await connect(makePad(), {
      controllerOnly: true,
    })
    pad.buttons[0] = { pressed: true, value: 1 }
    stream.key('KeyV', true, true)
    stream.key('KeyK', true)
    stream.mouseButton(0, true)
    stream.moveMouse(22, 8)
    tick()
    stream.releaseInputs()
    expect(messages).toContainEqual({ type: 'gamepadbutton', index: 0, pressed: true })
    expect(messages.every((event) => event.type.startsWith('gamepad'))).toBe(true)
    wrapper.unmount()
  })

  it('does not send held controls through a dialog when focus returns', async () => {
    let blocked = false
    const { stream, messages, tick, wrapper } = await connect(makePad({ buttons: { 0: true } }), {
      inputBlocked: () => blocked,
    })
    blocked = true
    stream.suspendGamepad()
    messages.length = 0
    window.dispatchEvent(new Event('focus'))
    stream.key('KeyW', true)
    stream.mouseButton(0, true)
    tick()
    expect(messages).toEqual([])
    blocked = false
    stream.resumeGamepad()
    stream.key('KeyW', true)
    expect(messages).toContainEqual({ type: 'key', code: 'KeyW', pressed: true })
    wrapper.unmount()
  })

  it('releases keys and mouse buttons once on focus loss', async () => {
    const { stream, messages, wrapper } = await connect(null)
    stream.key('KeyW', true)
    stream.mouseButton(2, true)
    window.dispatchEvent(new Event('blur'))
    window.dispatchEvent(new Event('blur'))
    expect(messages).toEqual([
      { type: 'key', code: 'KeyW', pressed: true },
      { type: 'mousebutton', button: 2, pressed: true },
      { type: 'key', code: 'KeyW', pressed: false },
      { type: 'mousebutton', button: 2, pressed: false },
    ])
    wrapper.unmount()
  })

  it('never retries a takeover with the original ticket when renewal fails', async () => {
    const renewTicket = vi
      .fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce('join')
    const { socket, wrapper } = await connect(null, { attached: true, renewTicket })
    vi.useFakeTimers()
    try {
      const reconnect = vi.fn(function () {
        this.close = vi.fn()
      })
      reconnect.OPEN = 1
      vi.stubGlobal('WebSocket', reconnect)
      socket.onclose()
      await vi.advanceTimersByTimeAsync(3000)
      expect(reconnect).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(3000)
      expect(reconnect).toHaveBeenCalledExactlyOnceWith('wss://streamarr.test/input', [
        'coordinator',
        'join',
      ])
    } finally {
      wrapper.unmount()
      vi.useRealTimers()
    }
  })
  it('reconnects a running session and cancels pending retries on leave', async () => {
    const { stream, socket, wrapper } = await connect(null)
    vi.useFakeTimers()
    try {
      const reconnect = vi.fn(function () {
        this.readyState = 1
        this.close = vi.fn()
      })
      reconnect.OPEN = 1
      vi.stubGlobal('WebSocket', reconnect)
      socket.onclose()
      expect(stream.status.value).toBe('reconnecting')
      vi.advanceTimersByTime(3000)
      expect(reconnect).toHaveBeenCalledWith('wss://streamarr.test/input', ['coordinator'])
      reconnect.mock.instances[0].onclose()
      wrapper.unmount()
      vi.advanceTimersByTime(30000)
      expect(reconnect).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })
  it('releases touch controls when a physical pad takes over', async () => {
    const { stream, messages, wrapper } = await connect(null)
    const touch = { buttons: Array(16).fill(false), sticks: [1, 0, 0, 0], triggers: [0, 255] }
    touch.buttons[7] = true
    stream.touchGamepad(touch)
    expect(messages).toContainEqual({ type: 'gamepadtrigger', index: 1, value: 255 })
    expect(messages).toContainEqual({ type: 'gamepadaxis', stick: 0, axis: 0, value: 1 })
    messages.length = 0
    window.dispatchEvent(Object.assign(new Event('gamepadconnected'), { gamepad: makePad() }))
    expect(messages).toContainEqual({ type: 'gamepadtrigger', index: 1, value: 0 })
    expect(messages).toContainEqual({ type: 'gamepadaxis', stick: 0, axis: 0, value: 0 })
    messages.length = 0
    stream.touchGamepad(touch)
    expect(messages).toEqual([])
    wrapper.unmount()
  })

  it('limits Coordinator rumble to the active controller and stops on focus loss', async () => {
    const pad = makePad()
    const actuator = { playEffect: vi.fn(), reset: vi.fn() }
    pad.vibrationActuator = actuator
    const { socket, wrapper } = await connect(pad)
    const send = async (player) => {
      socket.onmessage({
        data: JSON.stringify({ type: 'rumble', player, low: 65535, high: 0, duration: 9000 }),
      })
      await new Promise((resolve) => setTimeout(resolve, 0))
    }
    await send(1)
    expect(actuator.playEffect).not.toHaveBeenCalled()
    await send(0)
    expect(actuator.playEffect).toHaveBeenCalledWith('dual-rumble', {
      duration: 5000,
      strongMagnitude: 1,
      weakMagnitude: 0,
    })
    window.dispatchEvent(new Event('blur'))
    expect(actuator.reset).toHaveBeenCalledOnce()
    await send(0)
    expect(actuator.playEffect).toHaveBeenCalledOnce()
    wrapper.unmount()
  })

  it('keeps both sticks independent of RB and RT on standard Xbox pads', async () => {
    const { messages, pad, wrapper, tick } = await connect(makePad())
    pad.axes = [-1, 1, 1, -1]
    tick()
    expect(messages).toEqual([
      { type: 'gamepadaxis', stick: 0, axis: 0, value: -1 },
      { type: 'gamepadaxis', stick: 0, axis: 1, value: 1 },
      { type: 'gamepadaxis', stick: 1, axis: 0, value: 1 },
      { type: 'gamepadaxis', stick: 1, axis: 1, value: -1 },
    ])
    messages.length = 0
    pad.buttons[5] = { pressed: true, value: 1 }
    pad.buttons[7] = { pressed: true, value: 0.5 }
    tick()
    expect(messages).toEqual([
      { type: 'gamepadbutton', index: 5, pressed: true },
      { type: 'gamepadbutton', index: 7, pressed: true },
      { type: 'gamepadtrigger', index: 1, value: 128 },
    ])
    wrapper.unmount()
  })

  it('maps raw Linux Xbox axes and stick clicks without generating shoulder input', async () => {
    const raw = makePad({ mapping: '', axes: [0, 0, -1, 0, 0, -1, 0, 0] })
    raw.id = 'Microsoft X-Box 360 pad'
    raw.buttons.length = 11
    const { messages, pad, wrapper, tick } = await connect(raw)
    pad.axes[3] = 0.8
    pad.axes[4] = -0.5
    pad.buttons[10].pressed = true
    tick()
    expect(messages).toEqual([
      { type: 'gamepadbutton', index: 11, pressed: true },
      { type: 'gamepadaxis', stick: 1, axis: 0, value: 0.8 },
      { type: 'gamepadaxis', stick: 1, axis: 1, value: -0.5 },
    ])
    messages.length = 0
    pad.axes[5] = 0.5
    tick()
    expect(messages).toEqual([
      { type: 'gamepadbutton', index: 7, pressed: true },
      { type: 'gamepadtrigger', index: 1, value: 191 },
    ])
    wrapper.unmount()
  })

  it('preserves partial trigger pressure on WebSocket fallback and WebRTC recovery', async () => {
    const { channel, socket, messages, pad, tick, wrapper } = await connect(makePad())
    channel.readyState = 'closed'
    socket.send.mockClear()
    pad.buttons[7] = { pressed: true, value: 0.5 }
    tick()
    const fallback = socket.send.mock.calls.map(([text]) => JSON.parse(text))
    const button = { type: 'gamepadbutton', index: 7, pressed: true }
    const trigger = { type: 'gamepadtrigger', index: 1, value: 128 }
    expect(fallback.filter((m) => m.index === 7 || m.type === 'gamepadtrigger')).toEqual([
      button,
      { type: 'gamepadtrigger', index: 0, value: 0 },
      trigger,
    ])
    expect(messages).toEqual([])
    channel.readyState = 'open'
    tick()
    expect(messages).toContainEqual(trigger)
    messages.length = 0
    pad.buttons[7] = { pressed: false, value: 0 }
    tick()
    expect(messages).toEqual([
      { ...button, pressed: false },
      { ...trigger, value: 0 },
    ])
    wrapper.unmount()
  })

  it('releases held inputs on blur or unplug and resyncs on focus', async () => {
    const { messages, pad, wrapper, tick } = await connect(
      makePad({ buttons: { 5: true, 7: true }, axes: [0, 0, 1, 0] }),
    )
    const released = [
      { type: 'gamepadbutton', index: 5, pressed: false },
      { type: 'gamepadbutton', index: 7, pressed: false },
      { type: 'gamepadtrigger', index: 1, value: 0 },
      { type: 'gamepadaxis', stick: 1, axis: 0, value: 0 },
    ]
    window.dispatchEvent(new Event('blur'))
    tick()
    expect(messages).toEqual(released)
    window.dispatchEvent(new Event('focus'))
    tick()
    expect(messages).toContainEqual({ type: 'gamepadbutton', index: 5, pressed: true })
    messages.length = 0
    pad.connected = false
    tick()
    expect(messages).toEqual(released)
    wrapper.unmount()
  })
})

describe('Android Coordinator integration', () => {
  let socket, plugin, wrapper, stream, listeners, sent, id, phoneRumble, settings
  const onInputReset = vi.fn()
  const onPadMenu = vi.fn()
  function message(data) {
    socket.onmessage({ data: JSON.stringify(data) })
  }
  beforeEach(() => {
    listeners = {}
    sent = []
    plugin = {
      addListener: vi.fn((name, callback) => {
        listeners[name] = callback
        return Promise.resolve({ remove: () => delete listeners[name] })
      }),
      gameRumble: vi.fn().mockResolvedValue(null),
      gameRtc: vi.fn(async (request) => {
        if (request.action === 'open') {
          id = request.id
          listeners['game:rtc']({ id, type: 'ice', candidate: 'local', sdpMLineIndex: 0 })
          return { sdp: 'native-answer' }
        }
        if (request.action === 'sendPad') {
          sent.push(...request.messages.map((msg) => JSON.parse(msg)))
          return { sent: request.messages.length }
        }
        if (request.action === 'send') sent.push(JSON.parse(request.message))
      }),
    }
    vi.stubGlobal('Capacitor', { Plugins: { StreamarrPlayer: plugin } })
    vi.stubGlobal(
      'requestAnimationFrame',
      vi.fn(() => 1),
    )
    vi.stubGlobal('cancelAnimationFrame', vi.fn())
    vi.stubGlobal(
      'WebSocket',
      class {
        static OPEN = 1
        readyState = 1
        send = vi.fn()
        close = vi.fn()
        constructor(url) {
          this.url = url
          socket = this
        }
      },
    )
    phoneRumble = ref(false)
    settings = ref({ fps: 60, bitrate: 20, adaptive: true })
    ;({ stream, wrapper } = mountStreaming({
      android: true,
      phoneRumble,
      onInputReset,
      onPadMenu,
      quality: settings,
    }))
    stream.bindInput(makeVideo(), null)
    stream.connectWebSocket('test', '', '', 'wss://streamarr.test/input')
  })
  afterEach(() => {
    wrapper.unmount()
    vi.unstubAllGlobals()
  })
  it('leaves all parking and broadcast deadlines to the coordinator', () => {
    socket.onopen()
    expect(socket.send).not.toHaveBeenCalledWith(expect.stringContaining('idle_limits'))
  })
  it('keeps the transport open until the host acknowledges keep_active', async () => {
    expect(stream.keepGameActive()).toBe(true)
    expect(socket.send).toHaveBeenCalledWith(JSON.stringify({ type: 'keep_active' }))
    expect(socket.close).not.toHaveBeenCalled()
    message({ type: 'detached' })
    await vi.waitFor(() => expect(socket.close).toHaveBeenCalledOnce())
    expect(stream.keepGameActive()).toBe(false)
  })

  it('seeds Android Wi-Fi, passes pacing to WebRTC and ignores GCC in manual mode', async () => {
    settings.value.link = { frequency: 2412 }
    settings.value.framePacing = 'fast'
    message({ type: 'offer', sdp: 'offer' })
    await flushPromises()
    expect(plugin.gameRtc).toHaveBeenCalledWith(
      expect.objectContaining({ action: 'open', pacing: 'fast' }),
    )
    listeners['game:rtc']({ id, type: 'frame' })
    expect(socket.send).toHaveBeenCalledWith(
      JSON.stringify({ type: 'quality', bitrate: 15000, fps: 60 }),
    )
    message({ type: 'bandwidth', kbps: 10000 })
    await flushPromises()
    expect(socket.send).toHaveBeenLastCalledWith(
      JSON.stringify({ type: 'quality', bitrate: 9000, fps: 60 }),
    )
    settings.value.adaptive = false
    stream.applyQuality()
    message({ type: 'bandwidth', kbps: 2000 })
    await flushPromises()
    expect(socket.send).toHaveBeenLastCalledWith(
      JSON.stringify({ type: 'quality', bitrate: 20000, fps: 60 }),
    )
  })

  it('gives local Wi-Fi a head start without losing TURN candidates', async () => {
    settings.value.link = { network: 'wifi' }
    vi.useFakeTimers()
    try {
      message({ type: 'offer', sdp: 'offer' })
      await flushPromises()
      expect(plugin.gameRtc).toHaveBeenCalledWith(
        expect.objectContaining({ action: 'open', preferWifi: true }),
      )
      socket.send.mockClear()
      const ice = (type) =>
        listeners['game:rtc']({ id, type: 'ice', candidate: 'a typ ' + type + ' x' })
      ice('relay')
      ice('host')
      await vi.advanceTimersByTimeAsync(149)
      expect(socket.send).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(1)
      expect(socket.send).toHaveBeenCalledTimes(3)
      expect(socket.send.mock.calls[1][0]).toContain('typ host')
      expect(socket.send.mock.calls[2][0]).toContain('typ relay')
      ice('srflx')
      expect(socket.send.mock.calls[3][0]).toContain('typ srflx')
    } finally {
      vi.useRealTimers()
    }
  })

  it('overlaps a native renewal until the renderer confirms the first frame and recovers a known direct rate', async () => {
    wrapper.unmount()
    vi.useFakeTimers()
    settings.value = {
      fps: 120,
      adaptive: true,
      bitrate: 60,
      link: { network: 'wifi', frequency: 5200 },
    }
    const renewTicket = vi.fn(async () => ({ ws_ticket: 'fresh', ice_servers: [] }))
    ;({ stream, wrapper } = mountStreaming({ android: true, quality: settings, renewTicket }))
    let n = 0
    const base = plugin.gameRtc.getMockImplementation()
    plugin.gameRtc.mockImplementation(async (request) => {
      if (request.action !== 'stats') return base(request)
      n++
      return {
        rows: [
          {
            id: 'rx',
            type: 'inbound-rtp',
            kind: 'video',
            packetsReceived: n * 500,
            framesDecoded: n * 120,
          },
          {
            id: 'pair',
            type: 'candidate-pair',
            state: 'succeeded',
            localCandidateId: 'l',
            remoteCandidateId: 'r',
            currentRoundTripTime: 0.004,
          },
          { id: 'l', candidateType: 'host' },
          { id: 'r', candidateType: 'host' },
        ],
      }
    })
    try {
      stream.connectWebSocket('test', 'old', [], 'wss://streamarr.test/input')
      message({ type: 'offer', sdp: 'offer' })
      await flushPromises()
      listeners['game:rtc']({ id, type: 'frame' })
      await vi.advanceTimersByTimeAsync(4000)
      const old = socket
      const first = id
      settings.value.link.frequency = 2412
      await stream.handoff('wifi')
      await flushPromises()
      expect(socket).not.toBe(old)
      expect(old.close).not.toHaveBeenCalled()
      expect(new URL(socket.url).searchParams.get('handoff')).toBe('true')
      expect(new URL(socket.url).searchParams.get('prefer_lan')).toBe('true')
      message({ type: 'offer', sdp: 'offer' })
      await flushPromises()
      expect(plugin.gameRtc).toHaveBeenCalledWith(
        expect.objectContaining({ action: 'open', previousId: first }),
      )
      expect(plugin.gameRtc).not.toHaveBeenCalledWith({ action: 'close', id: first })
      listeners['game:rtc']({ id, type: 'frame', gapMs: 310.45 })
      expect(old.close).toHaveBeenCalledOnce()
      expect(plugin.gameRtc).toHaveBeenCalledWith({ action: 'close', id: first })
      await vi.advanceTimersByTimeAsync(1000)
      expect(stream.stats.value).toMatchObject({ gapMs: 310, target: 15 })
      await vi.advanceTimersByTimeAsync(2000)
      expect(stream.stats.value.target).toBe(35)
    } finally {
      vi.useRealTimers()
    }
  })

  it('applies game volume at native negotiation and while playing', async () => {
    stream.setGameVolume(0.35)
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    expect(plugin.gameRtc).toHaveBeenCalledWith(
      expect.objectContaining({ action: 'open', volume: 0.35 }),
    )
    stream.setGameVolume(0)
    expect(plugin.gameRtc).toHaveBeenCalledWith({ id, action: 'volume', volume: 0 })
  })
  it('queues early ICE and shows the native surface only on the first frame', async () => {
    message({ type: 'ice', candidate: 'remote', sdpMLineIndex: 0 })
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalledTimes(2))
    expect(JSON.parse(socket.send.mock.calls[0][0])).toEqual({
      type: 'answer',
      sdp: 'native-answer',
    })
    expect(plugin.gameRtc).toHaveBeenCalledWith(
      expect.objectContaining({ action: 'ice', candidate: 'remote' }),
    )
    expect(stream.streaming.value).toBe(false)
    listeners['game:rtc']({ id: 'stale', type: 'frame' })
    expect(stream.streaming.value).toBe(false)
    listeners['game:rtc']({ id, type: 'frame' })
    expect(document.body.classList.contains('streamarr-native-video')).toBe(true)
    await stream.stopStream()
    expect(document.body.classList.contains('streamarr-native-video')).toBe(false)
    expect(plugin.gameRtc).toHaveBeenCalledWith({ id, action: 'close' })
  })
  it('releases the virtual pad over the active transport on Android PiP without blur', async () => {
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    listeners['game:rtc']({ id, type: 'channel', open: true })
    listeners['game:rtc']({ id, type: 'frame' })
    stream.touchGamepad({ buttons: Array(16).fill(false), triggers: [0, 0], sticks: [1, 0, 0, -1] })
    sent.length = 0
    listeners['game:pad']({ reset: true })
    listeners['game:pad']({ reset: true })
    expect(onInputReset).toHaveBeenCalled()
    expect(sent).toEqual([
      { type: 'gamepadaxis', stick: 0, axis: 0, value: 0 },
      { type: 'gamepadaxis', stick: 1, axis: 1, value: 0 },
    ])
    expect(stream.streaming.value).toBe(true)
    expect(stream.controllerConnected.value).toBe(false)
  })
  it('routes game feedback to the phone only while the touch pad is active', async () => {
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    listeners['game:rtc']({ id, type: 'frame' })
    const pulse = { type: 'rumble', player: 0, low: 0, high: 65535, duration: 180 }
    message(pulse)
    await flushPromises()
    expect(plugin.gameRumble).not.toHaveBeenCalled()
    phoneRumble.value = true
    settings.value.rumbleStrength = 50
    message({ ...pulse, player: 1 })
    await flushPromises()
    expect(plugin.gameRumble).not.toHaveBeenCalled()
    message(pulse)
    await flushPromises()
    expect(plugin.gameRumble).toHaveBeenLastCalledWith({
      phone: true,
      strength: 128,
      duration: 180,
    })
    phoneRumble.value = false
    expect(plugin.gameRumble).toHaveBeenLastCalledWith({ phone: true, strength: 0, duration: 0 })
    phoneRumble.value = true
    settings.value.rumble = false
    message(pulse)
    await flushPromises()
    expect(plugin.gameRumble).toHaveBeenCalledTimes(2)
    settings.value.rumble = true
    message(pulse)
    await flushPromises()
    listeners['game:pad']({
      name: 'Xbox',
      buttons: Array(16).fill(false),
      sticks: [0, 0, 0, 0],
      triggers: [0, 0],
    })
    expect(plugin.gameRumble).toHaveBeenLastCalledWith({ phone: true, strength: 0, duration: 0 })
    message(pulse)
    await flushPromises()
    expect(plugin.gameRumble).toHaveBeenLastCalledWith({ strength: 128, duration: 180 })
  })
  it('boosts light phone effects and coalesces rapid replacements without reviving stopped pulses', async () => {
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    listeners['game:rtc']({ id, type: 'frame' })
    phoneRumble.value = true
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] })
    try {
      const pulse = { type: 'rumble', player: 0, low: 8192, high: 0, duration: 5000 }
      message(pulse)
      await vi.advanceTimersByTimeAsync(5)
      expect(plugin.gameRumble).toHaveBeenLastCalledWith({
        phone: true,
        strength: 128,
        duration: 5000,
      })
      message({ ...pulse, low: 17000 })
      message({ ...pulse, low: 65535 })
      await vi.advanceTimersByTimeAsync(49)
      expect(plugin.gameRumble).toHaveBeenCalledTimes(1)
      await vi.advanceTimersByTimeAsync(1)
      expect(plugin.gameRumble).toHaveBeenLastCalledWith({
        phone: true,
        strength: 255,
        duration: 4950,
      })
      message({ ...pulse, low: 65535 })
      await vi.advanceTimersByTimeAsync(60)
      expect(plugin.gameRumble).toHaveBeenCalledTimes(2)
      message({ ...pulse, low: 0, duration: 0 })
      await vi.advanceTimersByTimeAsync(1)
      expect(plugin.gameRumble).toHaveBeenLastCalledWith({ phone: true, strength: 0, duration: 0 })
      message({ ...pulse, duration: 8 })
      message(pulse)
      await vi.advanceTimersByTimeAsync(1)
      expect(plugin.gameRumble).toHaveBeenLastCalledWith({
        phone: true,
        strength: 128,
        duration: 55,
      })
      phoneRumble.value = false
      await vi.advanceTimersByTimeAsync(100)
      expect(plugin.gameRumble).toHaveBeenLastCalledWith({ phone: true, strength: 0, duration: 0 })
    } finally {
      vi.useRealTimers()
    }
  })
  it('keeps native Xbox axes independent, ignores duplicate browser input and releases on unplug', async () => {
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    listeners['game:rtc']({ id, type: 'channel', open: true })
    listeners['game:rtc']({ id, type: 'frame' })
    const buttons = Array(16).fill(false)
    const pad = { name: 'Xbox', buttons, sticks: [0, 0, 1, -1], triggers: [0, 0], eventTime: 12345 }
    listeners['game:pad'](pad)
    const calls = plugin.gameRtc.mock.calls.filter(([req]) => req.action === 'sendPad')
    expect(calls).toHaveLength(1)
    expect(calls[0][0]).toMatchObject({ eventTime: 12345, id })
    expect(calls[0][0].messages).toHaveLength(22)
    window.dispatchEvent(
      Object.assign(new Event('gamepadconnected'), { gamepad: makePad({ buttons: { 5: true } }) }),
    )
    expect(stream.controllerName.value).toBe('Xbox')
    expect(sent).toContainEqual({ type: 'gamepadaxis', stick: 1, axis: 0, value: 1 })
    expect(sent.some((m) => m.pressed)).toBe(false)
    listeners['game:pad']({
      ...pad,
      buttons: buttons.map((_, i) => i === 5 || i === 7),
      triggers: [0, 140],
    })
    expect(sent).toContainEqual({ type: 'gamepadtrigger', index: 1, value: 140 })
    message({ type: 'rumble', player: 0, low: 65535, high: 0, duration: 12000 })
    await vi.waitFor(() =>
      expect(plugin.gameRumble).toHaveBeenCalledWith({ strength: 255, duration: 5000 }),
    )
    sent.length = 0
    listeners['game:pad']({ disconnected: true })
    expect(sent).toContainEqual({ type: 'gamepadbutton', index: 5, pressed: false })
    expect(sent).toContainEqual({ type: 'gamepadtrigger', index: 1, value: 0 })
    expect(stream.controllerConnected.value).toBe(false)
  })
  it('sends only the unsent part of a pad update over WebSocket', async () => {
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    listeners['game:rtc']({ id, type: 'channel', open: true })
    listeners['game:rtc']({ id, type: 'frame' })
    const pad = { buttons: Array(16).fill(false), sticks: [0, 0, 0, 0], triggers: [0, 0] }
    stream.touchGamepad(pad)
    await flushPromises()
    socket.send.mockClear()
    plugin.gameRtc.mockResolvedValueOnce({ sent: 1 })
    stream.touchGamepad({ ...pad, sticks: [1, -1, 0, 0] })
    await flushPromises()
    expect(socket.send).toHaveBeenCalledTimes(1)
    expect(JSON.parse(socket.send.mock.calls[0][0])).toEqual({
      type: 'gamepadaxis',
      stick: 0,
      axis: 1,
      value: -1,
    })
  })
  it('releases the game during media controls and consumes held menu buttons until release', async () => {
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    listeners['game:rtc']({ id, type: 'channel', open: true })
    listeners['game:rtc']({ id, type: 'frame' })
    const send = (...keys) =>
      listeners['game:pad']({
        name: 'Xbox',
        buttons: Array.from({ length: 16 }, (_, i) => keys.includes(i)),
        sticks: [0, 0, 0, 0],
        triggers: [0, 0],
      })
    send()
    sent.length = 0
    send(8)
    send(8, 9)
    expect(onPadMenu).toHaveBeenCalledWith('guide')
    expect(sent.some((m) => m.pressed)).toBe(false)
    onPadMenu.mockClear()
    send()
    send(8)
    send()
    expect(sent).toContainEqual({ type: 'gamepadbutton', index: 8, pressed: true })
    expect(sent).toContainEqual({ type: 'gamepadbutton', index: 8, pressed: false })
    send(5)
    listeners['game:pad']({ guide: true })
    expect(onPadMenu).toHaveBeenCalledWith('guide')
    stream.capturePad(true)
    expect(sent).toContainEqual({ type: 'gamepadbutton', index: 5, pressed: false })
    sent.length = 0
    send()
    send(0)
    send(0)
    expect(onPadMenu.mock.calls).toEqual([['guide'], ['activate']])
    stream.capturePad(false)
    send(0)
    expect(sent).toHaveLength(0)
    send()
    expect(sent.some((m) => m.pressed)).toBe(false)
    send(0)
    expect(sent).toContainEqual({ type: 'gamepadbutton', index: 0, pressed: true })
  })

  it('uses the D-pad and either stick with hold repeat only inside the menu', () => {
    vi.useFakeTimers()
    try {
      onPadMenu.mockClear()
      stream.capturePad(true)
      const move = (sticks, key) =>
        listeners['game:pad']({
          name: 'Xbox',
          buttons: Array.from({ length: 16 }, (_, i) => i === key),
          sticks,
          triggers: [0, 0],
        })
      move([0.2, 0, 0, 0])
      expect(onPadMenu).not.toHaveBeenCalled()
      move([0, -1, 0, 0])
      move([0, 0, 0.9, 0.2])
      move([0, 0, 0, 0], 13)
      vi.advanceTimersByTime(430)
      expect(onPadMenu.mock.calls.flat()).toEqual(['up', 'right', 'down', 'down'])
      stream.capturePad(false)
      vi.advanceTimersByTime(1000)
      expect(onPadMenu).toHaveBeenCalledTimes(4)
    } finally {
      vi.useRealTimers()
    }
  })

  it('lowers bitrate on consecutive loss samples, recovers slowly and reconnects on stalled frames', async () => {
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalled())
    let received = 100,
      lost = 0,
      frame = 10
    plugin.gameRtc.mockImplementation(async ({ action }) => {
      if (action === 'stats')
        return {
          battery: 73,
          rendered: Math.floor(frame / 2),
          renderSkipped: 4,
          frameP95: 33.25,
          chargeUah: 3200000,
          rows: [
            {
              type: 'inbound-rtp',
              kind: 'video',
              id: 'rx',
              packetsReceived: received,
              packetsLost: lost,
              framesDecoded: frame,
              totalDecodeTime: 1 + frame * 0.003,
            },
            {
              id: 'active',
              type: 'candidate-pair',
              state: 'succeeded',
              nominated: true,
              currentRoundTripTime: 0.021,
            },
            { id: 'unused', type: 'candidate-pair', state: 'succeeded', currentRoundTripTime: 0.3 },
          ],
        }
    })
    vi.useFakeTimers()
    try {
      listeners['game:rtc']({ id, type: 'frame' })
      async function sample(missing, stalled = false) {
        received += 100
        lost += missing
        if (!stalled) frame += 60
        await vi.advanceTimersByTimeAsync(1000)
      }
      message({ type: 'timing', capture_ms: 1.25, encode_ms: 2.5 })
      await flushPromises()
      await sample(0)
      expect(stream.stats.value).toMatchObject({ captureMs: 1.25, encodeMs: 2.5 })
      await sample(5)
      expect(stream.stats.value.target).toBe(20)
      await sample(5)
      expect(stream.stats.value.captureMs).toBeUndefined()
      expect(stream.stats.value.encodeMs).toBeUndefined()
      expect(stream.stats.value).toMatchObject({
        fps: 30,
        decodedFps: 60,
        averageFps: 30,
        renderSkipped: 4,
        frameP95: 33.25,
        chargeUah: 3200000,
      })
      expect(stream.stats.value.decodeTime).toBe('3.0')
      expect(stream.stats.value.target).toBe(15)
      expect(stream.stats.value.reduced).toBe(true)
      expect(stream.stats.value.battery).toBe(73)
      for (let i = 0; i < 12; i++) await sample(0)
      expect(stream.stats.value.target).toBe(16)
      expect(stream.stats.value.reduced).toBe(false)
      socket.send.mockClear()
      expect(stream.stats.value.rtt).toBe(21)
      expect(stream.stats.value.stalled).toBe(false)
      for (let i = 0; i < 2; i++) await sample(0, true)
      expect(stream.stats.value.stalled).toBe(true)
      for (let i = 0; i < 7; i++) await sample(0, true)
      expect(
        socket.send.mock.calls.filter(([msg]) => JSON.parse(msg).type === 'keyframe'),
      ).toHaveLength(4)
      expect(socket.send).toHaveBeenCalledWith(JSON.stringify({ type: 'keyframe' }))
      expect(stream.status.value).toBe('reconnecting')
    } finally {
      vi.useRealTimers()
    }
  })

  function mockWebView() {
    vi.stubGlobal('RTCSessionDescription', class {})
    vi.stubGlobal(
      'RTCPeerConnection',
      class {
        setRemoteDescription = vi.fn()
        setLocalDescription = vi.fn()
        createAnswer = vi.fn(async () => ({ sdp: 'web-answer' }))
        close = vi.fn()
      },
    )
  }
  describe('native Android reconnects', () => {
    const offer = { type: 'offer', sdp: 'a=rtpmap:96 AV1/90000' }
    let renewTicket
    const order = () => new URL(socket.url).searchParams.get('codecs')
    beforeEach(async () => {
      wrapper.unmount()
      await flushPromises()
      vi.useFakeTimers()
      vi.spyOn(document, 'hasFocus').mockReturnValue(false)
      renewTicket = vi.fn(async () => 'renewed')
      ;({ stream, wrapper } = mountStreaming({ android: true, renewTicket }))
      stream.bindInput(makeVideo(), null)
      stream.connectWebSocket('sid', 'first', [], 'wss://streamarr.test/input', ['av1', 'hevc'])
      message(offer)
      await vi.advanceTimersByTimeAsync(1)
      listeners['game:rtc']({ id, type: 'frame' })
    })
    afterEach(() => {
      vi.restoreAllMocks()
      vi.useRealTimers()
    })
    it('rejoins a visible PiP on ICE failure before a frame without demoting AV1', async () => {
      socket.onclose()
      await vi.advanceTimersByTimeAsync(3000)
      message(offer)
      await vi.advanceTimersByTimeAsync(1)
      listeners['game:rtc']({ id, type: 'failed' })
      await vi.advanceTimersByTimeAsync(6000)
      expect(order()).toBe('av1,hevc,h264')
      expect(renewTicket).toHaveBeenCalledTimes(2)
      message(offer)
      await vi.advanceTimersByTimeAsync(1)
      listeners['game:rtc']({ id, type: 'frame' })
      expect(stream.streaming.value).toBe(true)
    })
    it('parks an established stream on hide without treating the acknowledgement as an exit', async () => {
      const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
      document.dispatchEvent(new Event('visibilitychange'))
      expect(socket.send).toHaveBeenLastCalledWith(JSON.stringify({ type: 'keep_active' }))
      message({ type: 'detached' })
      await vi.advanceTimersByTimeAsync(40000)
      expect(socket.close).toHaveBeenCalledOnce()
      expect(renewTicket).not.toHaveBeenCalled()
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
      await vi.advanceTimersByTimeAsync(1)
      expect(renewTicket).toHaveBeenCalledOnce()
      expect(order()).toBe('av1,hevc,h264')
    })
    it('does not resume an explicit leave after a visibility change', async () => {
      stream.keepGameActive()
      const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
      document.dispatchEvent(new Event('visibilitychange'))
      message({ type: 'detached' })
      await vi.advanceTimersByTimeAsync(1)
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
      expect(renewTicket).not.toHaveBeenCalled()
      expect(stream.status.value).toBe('idle')
    })
    it('resumes once after a long background pause and cancels deferred work on leave', async () => {
      const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
      socket.onclose()
      await vi.advanceTimersByTimeAsync(40000)
      expect(renewTicket).not.toHaveBeenCalled()
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
      document.dispatchEvent(new Event('visibilitychange'))
      await vi.advanceTimersByTimeAsync(1)
      expect(renewTicket).toHaveBeenCalledOnce()
      expect(order()).toBe('av1,hevc,h264')
      hidden.mockReturnValue(true)
      socket.onclose()
      await vi.advanceTimersByTimeAsync(6000)
      await stream.stopStream()
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
      expect(renewTicket).toHaveBeenCalledOnce()
    })
    it('gives a late offer a full first-frame window', async () => {
      socket.onclose()
      await vi.advanceTimersByTimeAsync(10500)
      message(offer)
      await vi.advanceTimersByTimeAsync(2000)
      listeners['game:rtc']({ id, type: 'frame' })
      expect(stream.streaming.value).toBe(true)
      expect(renewTicket).toHaveBeenCalledOnce()
    })
    it.each([
      [0, 0, 'av1,hevc,h264'],
      [12, 0, 'hevc,h264'],
      [12, 10, 'av1,hevc,h264'],
    ])(
      'handles a first-frame timeout with %i received and %i decoded',
      async (framesReceived, framesDecoded, expected) => {
        socket.onclose()
        await vi.advanceTimersByTimeAsync(3000)
        message(offer)
        await vi.advanceTimersByTimeAsync(1)
        plugin.gameRtc.mockResolvedValueOnce({
          rows: [{ id: 'rx', type: 'inbound-rtp', kind: 'video', framesReceived, framesDecoded }],
        })
        await vi.advanceTimersByTimeAsync(14000)
        expect(order()).toBe(expected)
      },
    )
  })
  it('keeps the native image through retry exhaustion and waits for a new frame', async () => {
    vi.useFakeTimers()
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    try {
      message({ type: 'offer', sdp: 'offer' })
      await vi.advanceTimersByTimeAsync(1)
      listeners['game:rtc']({ id, type: 'frame' })
      socket.onclose()
      expect(stream.status.value).toBe('reconnecting')
      expect(document.body.classList.contains('streamarr-native-video')).toBe(true)
      await vi.advanceTimersByTimeAsync(3000)
      socket.onclose()
      await vi.advanceTimersByTimeAsync(6000)
      socket.onclose()
      expect(stream.status.value).toBe('interrupted')
      expect(document.body.classList.contains('streamarr-native-video')).toBe(true)
      stream.retryConnection()
      message({ type: 'offer', sdp: 'offer' })
      await vi.advanceTimersByTimeAsync(1)
      expect(stream.streaming.value).toBe(false)
      listeners['game:rtc']({ id, type: 'frame' })
      expect(stream.status.value).toBe('streaming')
      await stream.stopStream()
      expect(document.body.classList.contains('streamarr-native-video')).toBe(false)
    } finally {
      vi.restoreAllMocks()
      vi.useRealTimers()
    }
  })
  it('uses the WebView for a retry if the first native frame times out', async () => {
    mockWebView()
    vi.useFakeTimers()
    try {
      message({ type: 'offer', sdp: 'offer' })
      await vi.advanceTimersByTimeAsync(20001)
      expect(stream.status.value).toBe('error')
      await stream.stopStream()
      stream.connectWebSocket('retry', '', '', 'wss://streamarr.test/input')
      message({ type: 'offer', sdp: 'offer' })
      await vi.advanceTimersByTimeAsync(1)
      expect(JSON.parse(socket.send.mock.calls[0][0]).sdp).toBe('web-answer')
    } finally {
      vi.useRealTimers()
    }
  })
  it('uses the WebView on native negotiation failure without sending two answers', async () => {
    plugin.gameRtc.mockRejectedValueOnce(new Error('unsupported'))
    mockWebView()
    message({ type: 'offer', sdp: 'offer' })
    await vi.waitFor(() => expect(socket.send).toHaveBeenCalledTimes(1))
    expect(JSON.parse(socket.send.mock.calls[0][0])).toEqual({ type: 'answer', sdp: 'web-answer' })
  })
})

it('uses the same loss thresholds for native desktop and recovers within the ceiling', () => {
  const nativeQuality = vi.fn()
  const quality = { value: { fps: 60, bitrate: 20, adaptive: true } }
  const { stream, wrapper } = mountStreaming({ quality, nativeQuality })
  const sample = (n, lost) =>
    stream.sampleNativeStats({ packets_received: n * 100, packets_lost: lost })
  sample(0, 0)
  sample(1, 4)
  expect(nativeQuality).not.toHaveBeenCalled()
  sample(2, 8)
  expect(nativeQuality).toHaveBeenCalledWith({ bitrate: 15000, fps: 60 })
  for (let n = 3; n <= 14; n++) sample(n, 8)
  expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 16000, fps: 60 })
  quality.value.adaptive = false
  stream.applyQuality()
  sample(15, 18)
  sample(16, 28)
  expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 20000, fps: 60 })
  wrapper.unmount()
})

it('reacts immediately to severe loss and discards stale evidence after a counter reset', () => {
  const nativeQuality = vi.fn()
  const { stream, wrapper } = mountStreaming({
    quality: { value: { bitrate: 40, fps: 60, adaptive: true } },
    nativeQuality,
  })
  const sample = (packets_received, packets_lost) =>
    stream.sampleNativeStats({ packets_received, packets_lost })
  sample(100, 0)
  sample(180, 20)
  expect(nativeQuality).toHaveBeenCalledWith({ bitrate: 24000, fps: 60 })
  sample(280, 24)
  sample(0, 0)
  sample(100, 3)
  expect(nativeQuality).toHaveBeenCalledTimes(1)
  sample(200, 6)
  expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 18000, fps: 60 })
  wrapper.unmount()
})

it('waits for encoder feedback and recovers only with advancing native frames', () => {
  const nativeQuality = vi.fn()
  const { stream, wrapper } = mountStreaming({
    quality: { value: { bitrate: 20, fps: 60, adaptive: true } },
    nativeQuality,
  })
  let packets_received = 0,
    packets_lost = 0,
    frames = 0
  function sample(loss, decoded = 60) {
    packets_received += 100
    packets_lost += loss
    frames += decoded
    stream.sampleNativeStats({ packets_received, packets_lost, frames })
  }
  sample(0)
  for (let n = 0; n < 3; n++) sample(20)
  expect(nativeQuality.mock.calls).toEqual([[{ bitrate: 12000, fps: 60 }]])
  sample(20)
  expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 7000, fps: 60 })
  for (let n = 0; n < 15; n++) sample(0, 0)
  expect(nativeQuality).toHaveBeenCalledTimes(2)
  for (let n = 0; n < 6; n++) sample(0)
  expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 11000, fps: 60 })
  for (let n = 0; n < 100; n++) sample(0)
  expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 20000, fps: 60 })
  wrapper.unmount()
})

it('renews the same game with the new origin before an old socket times out', async () => {
  const { linkRoute, setServerUrl } = await import('src/platform/authStorage')
  const local = 'https://home.internal'
  setServerUrl(local)
  const sockets = []
  vi.useFakeTimers()
  vi.stubGlobal(
    'WebSocket',
    class {
      static OPEN = 1
      readyState = 1
      close = vi.fn()
      constructor(url, protocols) {
        sockets.push({ url, protocols, socket: this })
      }
    },
  )
  const renewTicket = vi.fn(async () => ({
    ws_ticket: 'fresh',
    ice_servers: [{ urls: 'turn:public' }],
  }))
  const { stream, wrapper } = mountStreaming({ android: true, renewTicket })
  try {
    stream.connectWebSocket('sid', 'old', [], 'wss://home.internal/api/coordinator-ws/sid')
    let finish
    renewTicket.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve
        }),
    )
    linkRoute.value = { local, remote: 'https://remote.test' }
    await vi.advanceTimersByTimeAsync(1)
    expect(renewTicket).toHaveBeenCalledOnce()
    expect(sockets[0].socket.close).not.toHaveBeenCalled()
    finish({ ws_ticket: 'fresh' })
    await vi.advanceTimersByTimeAsync(1)
    expect(sockets[0].socket.close).toHaveBeenCalledOnce()
    expect(renewTicket).toHaveBeenCalledWith('sid')
    expect(sockets[1].protocols).toEqual(['coordinator', 'fresh'])
    expect(new URL(sockets[1].url).origin).toBe('wss://remote.test')
    expect(new URL(sockets[1].url).search).toBe(new URL(sockets[0].url).search)
    linkRoute.value = null
    await vi.advanceTimersByTimeAsync(400)
    expect(new URL(sockets[2].url).origin).toBe('wss://home.internal')
    await stream.handoff('wifi')
    expect(sockets).toHaveLength(3)
    await vi.advanceTimersByTimeAsync(2000)
    await Promise.all([stream.handoff('wifi'), stream.handoff('wifi')])
    await vi.advanceTimersByTimeAsync(1)
    expect(sockets).toHaveLength(4)
    expect(sockets[3].url).toBe(sockets[2].url)
    expect(sockets[3].protocols).toEqual(['coordinator', 'fresh'])
    expect(renewTicket).toHaveBeenLastCalledWith('sid')
  } finally {
    wrapper.unmount()
    linkRoute.value = null
    localStorage.clear()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  }
})

it.each([{ rtt_ms: 180 }, { jitter_ms: 44 }, { decode_ms: 42, fps: 25 }])(
  'adapts to sustained pressure without packet loss %j',
  (values) => {
    const nativeQuality = vi.fn()
    const { stream, wrapper } = mountStreaming({
      quality: { value: { fps: 60, bitrate: 20, adaptive: true } },
      nativeQuality,
    })
    for (let i = 1; i <= 4; i++)
      stream.sampleNativeStats({
        frames: i * 30,
        packets_received: i * 100,
        packets_lost: 0,
        rtt_ms: 20,
        ...(i > 1 ? values : {}),
      })
    expect(nativeQuality).toHaveBeenCalledExactlyOnceWith({ bitrate: 15000, fps: 60 })
    wrapper.unmount()
  },
)

it('paces a slow desktop decoder without cutting bitrate on a clean connection', () => {
  const nativeQuality = vi.fn()
  const { stream, wrapper } = mountStreaming({
    quality: { value: { fps: 120, bitrate: 69, adaptive: true, dynamicResolution: true } },
    nativeQuality,
  })
  let i = 0
  const report = (decode, jitter = 1) =>
    stream.sampleNativeStats({
      frames: ++i * 72,
      packets_received: i * 3200,
      packets_lost: 0,
      rtt_ms: 3,
      jitter_ms: jitter,
      fps: 72,
      decode_ms: decode,
    })
  try {
    // At 13 ms per frame, 90 FPS is within budget but 120 FPS is not.
    for (let n = 0; n < 30; n++) report(13)
    expect(nativeQuality.mock.calls).toEqual([[{ bitrate: 69000, fps: 90, scale: 100 }]])
    for (let n = 0; n < 6; n++) report(4)
    expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 69000, fps: 120, scale: 100 })
    report(13, 45)
    report(13, 45)
    expect(nativeQuality).toHaveBeenLastCalledWith({ bitrate: 52000, fps: 120, scale: 100 })
  } finally {
    wrapper.unmount()
  }
})

it('reduces Android high refresh rates before scaling and respects manual control', () => {
  const send = vi.fn()
  vi.stubGlobal(
    'WebSocket',
    class {
      static OPEN = 1
      readyState = 1
      send = send
      close = vi.fn()
    },
  )
  const quality = ref({ bitrate: 20, fps: 120, adaptive: true, dynamicResolution: true })
  const { stream, wrapper } = mountStreaming({ android: true, quality })
  try {
    stream.connectWebSocket('sid', 'ticket', [], 'wss://server.test/api/coordinator-ws/sid', [
      'av1',
    ])
    let packets = 0,
      lost = 0
    const report = (loss) =>
      stream.sampleNativeStats({
        packets_received: (packets += 100),
        packets_lost: (lost += loss),
        frames: packets,
      })
    const last = () => JSON.parse(send.mock.lastCall[0])
    report(0)
    for (let i = 0; i < 5; i++) report(10)
    expect(last()).toMatchObject({ scale: 100, fps: 90 })
    for (let i = 0; i < 5; i++) report(10)
    expect(last()).toMatchObject({ scale: 100, fps: 60 })
    for (let i = 0; i < 5; i++) report(10)
    expect(last()).toMatchObject({ scale: 80, fps: 60 })
    for (let i = 0; i < 6; i++) report(0)
    expect(last()).toMatchObject({ scale: 80, fps: 90 })
    for (let i = 0; i < 6; i++) report(0)
    expect(last()).toMatchObject({ scale: 80, fps: 120 })
    for (let i = 0; i < 12; i++) report(0)
    expect(last()).toMatchObject({ scale: 100, fps: 120 })
    quality.value.fps = 60
    stream.applyQuality(false, true)
    expect(last().fps).toBe(60)
    quality.value.fps = 120
    stream.applyQuality(false, true)
    for (let i = 0; i < 5; i++) report(0)
    expect(last().fps).toBe(60)
    report(0)
    expect(last().fps).toBe(90)
    for (let i = 0; i < 15; i++) report(10)
    expect(last().scale).toBe(67)
    quality.value.adaptive = false
    stream.applyQuality()
    expect(last()).toMatchObject({ scale: 100, fps: 120, bitrate: 20000 })
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})

it('paces only sustained congestion and slowly restores the exact FPS cap', () => {
  const nativeQuality = vi.fn()
  const quality = ref({ bitrate: 20, fps: 55, adaptive: true })
  const { stream, wrapper } = mountStreaming({ quality, nativeQuality })
  let packets = 0,
    lost = 0
  function report(loss) {
    stream.sampleNativeStats({
      packets_received: (packets += 100),
      packets_lost: (lost += loss),
      frames: packets,
    })
  }
  report(0)
  for (let i = 0; i < 4; i++) report(10)
  expect(stream.stats.value.targetFps).toBe(55)
  report(10)
  expect(stream.stats.value.targetFps).toBe(45)
  for (let i = 0; i < 5; i++) report(0)
  expect(stream.stats.value.targetFps).toBe(45)
  report(0)
  expect(nativeQuality.mock.lastCall[0].fps).toBe(55)
  for (let i = 0; i < 5; i++) report(10)
  quality.value.adaptive = false
  stream.applyQuality()
  expect(nativeQuality.mock.lastCall[0]).toEqual({ bitrate: 20000, fps: 55 })
  wrapper.unmount()
})

it('drops failed encoders in order while retaining session and fit bounds', async () => {
  const sockets = []
  vi.stubGlobal(
    'WebSocket',
    class {
      static OPEN = 1
      readyState = 1
      close = vi.fn()
      constructor(url) {
        this.url = new URL(url)
        sockets.push(this)
      }
    },
  )
  const renewTicket = vi.fn(async () => 'renewed')
  const { stream, wrapper } = mountStreaming({ android: true, renewTicket })
  try {
    stream.connectWebSocket(
      'sid',
      'first',
      [],
      'wss://server.test/api/coordinator-ws/sid?fit_width=1920',
      ['av1', 'hevc'],
    )
    for (const [i, codecs] of ['av1,hevc,h264', 'hevc,h264', 'h264'].entries()) {
      expect(sockets[i].url.searchParams.get('codecs')).toBe(codecs)
      expect(sockets[i].url.searchParams.get('motion')).toBe('true')
      expect(sockets[i].url.searchParams.get('fit_width')).toBe('1920')
      sockets[i].onmessage({
        data: JSON.stringify(
          i === 0 ? { type: 'pipeline_error' } : { error: 'WebRTC start failed' },
        ),
      })
      await flushPromises()
    }
    expect(renewTicket).toHaveBeenCalledTimes(2)
    expect(sockets).toHaveLength(3)
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})

it('uses desktop bandwidth feedback and scales the encoder without resizing the game', () => {
  const nativeQuality = vi.fn()
  const quality = {
    value: {
      bitrate: 40,
      fps: 60,
      adaptive: true,
      dynamicResolution: true,
      framePacing: 'balanced',
    },
  }
  const { stream, wrapper } = mountStreaming({ quality, nativeQuality, nativeInput: vi.fn() })
  stream.sampleNativeStats({ packets_received: 100, packets_lost: 0, gcc_kbps: 10000 })
  expect(nativeQuality).toHaveBeenCalledWith({
    bitrate: 9000,
    fps: 60,
    scale: 100,
    framePacing: 'balanced',
  })
  for (let n = 1; n <= 6; n++)
    stream.sampleNativeStats({ packets_received: 100 + n * 90, packets_lost: n * 10 })
  expect(nativeQuality.mock.calls.some(([p]) => p.scale === 80)).toBe(true)
  quality.value.adaptive = false
  stream.applyQuality()
  expect(nativeQuality).toHaveBeenLastCalledWith({
    bitrate: 40000,
    fps: 60,
    scale: 100,
    framePacing: 'balanced',
  })
  wrapper.unmount()
})
