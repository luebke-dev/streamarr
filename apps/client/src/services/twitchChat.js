// Anonymous, read-only IRC. Never send Streamarr credentials or the broadcast key.
export function normalizeChannel(input) {
  const name = input.trim().replace(/^#/, '').toLowerCase()
  return /^[a-z0-9_]{1,25}$/.test(name) ? name : ''
}

export function chatLines(lines, line, channel) {
  const parts = line.match(
    /^(?:@([^ ]+) )?(?::([^ ]+) )?(PRIVMSG|CLEARMSG|CLEARCHAT) #([^ ]+)(?: :(.*))?$/,
  )
  if (!parts || parts[4] !== channel) return lines
  const [, raw, prefix, command, , text] = parts
  const tags = Object.fromEntries((raw || '').split(';').map((pair) => pair.split('=')))
  if (command === 'CLEARMSG') return lines.filter((m) => m.id !== tags['target-msg-id'])
  if (command === 'CLEARCHAT')
    return text ? lines.filter((m) => m.login !== text.toLowerCase()) : []
  if (!text || !prefix) return lines
  const login = prefix.split('!')[0]
  return [
    ...lines.slice(-4),
    {
      id: tags.id,
      received: Date.now(),
      login,
      name: tags['display-name'] || login,
      text: text.startsWith('\x01ACTION ') ? text.slice(8).replace('\x01', '') : text,
    },
  ]
}

export function listenToChat(channel, onLine, onState) {
  if (!channel || normalizeChannel(channel) !== channel) throw new Error('Invalid channel')
  let socket, retry, timeout
  let delay = 2000
  let stopped = false
  function reconnect() {
    clearTimeout(timeout)
    if (stopped) return
    onState('retry')
    retry = setTimeout(connect, delay)
    delay = Math.min(60000, delay * 2)
  }
  function connect() {
    if (stopped) return
    try {
      socket = new WebSocket('wss://irc-ws.chat.twitch.tv:443')
    } catch {
      reconnect()
      return
    }
    const ws = socket
    function watchdog(ms) {
      clearTimeout(timeout)
      timeout = setTimeout(() => ws.close(), ms)
    }
    watchdog(15000)
    ws.onopen = () => {
      if (stopped) return
      ws.send('CAP REQ :twitch.tv/tags twitch.tv/commands')
      ws.send('NICK justinfan' + Math.floor(100000 + Math.random() * 900000))
    }
    ws.onclose = reconnect
    ws.onmessage = ({ data }) => {
      if (stopped || ws.readyState !== 1) return
      for (const line of data.split('\r\n')) {
        if (!line) continue
        if (line.startsWith('PING ')) {
          ws.send('PONG ' + line.slice(5))
          watchdog(360000)
          continue
        }
        const command = line.match(/^(?:@\S+ )?(?::\S+ )?(\w+)/)?.[1]
        if (command === '001') ws.send('JOIN #' + channel)
        else if (command === 'RECONNECT') ws.close()
        else if (command === 'ROOMSTATE' || command === 'PRIVMSG') {
          delay = 2000
          watchdog(360000)
          onState('waiting')
        }
        onLine(line)
      }
    }
  }
  connect()
  return () => {
    stopped = true
    clearTimeout(retry)
    clearTimeout(timeout)
    socket?.close()
  }
}
