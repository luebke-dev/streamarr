// Use the active transport, not a standby pair that also passed ICE checks.
export function gameTransport(report, rtcpRtt = 0) {
  let selected,
    pair,
    audioCodec,
    payload = 0
  report.forEach((row) => {
    if (row.type === 'transport' && row.selectedCandidatePairId)
      selected = row.selectedCandidatePairId
    if (row.type === 'inbound-rtp') {
      payload += Number(row.bytesReceived) || 0
      if ((row.kind ?? row.mediaType) === 'audio') {
        audioCodec = report.get(row.codecId)?.mimeType?.replace('audio/', '')
      }
    }
    if (row.type === 'candidate-pair' && row.state === 'succeeded' && (!pair || row.nominated))
      pair = row
  })
  pair = report.get(selected) ?? pair
  const local = report.get(pair?.localCandidateId)?.candidateType
  const remote = report.get(pair?.remoteCandidateId)?.candidateType
  const iceRtt = pair?.currentRoundTripTime * 1000
  return {
    audioCodec,
    route: local === 'relay' || remote === 'relay' ? 'turn' : local && remote ? 'direct' : null,
    rtt: Number.isFinite(iceRtt) && iceRtt > 0 ? iceRtt : rtcpRtt,
    availableMbps:
      pair?.availableIncomingBitrate > 0
        ? pair.availableIncomingBitrate / 1e6
        : report.downstreamKbps > 0
          ? report.downstreamKbps / 1000
          : undefined,
    payload,
  }
}

// Keep the measurement numeric for adaptation and history. Only round for display.
export function pingLabel(ms) {
  if (!Number.isFinite(ms) || ms <= 0) return null
  return ms < 1 ? '<1' : String(Math.round(ms))
}

export function relayProjection(usage, now = Date.now()) {
  const row = usage?.months?.[0]
  if (!usage?.collecting || !row?.updated || !Number.isFinite(row.bytes)) return null
  const start = Date.parse(row.month + '-01T00:00:00Z')
  const end = new Date(start)
  end.setUTCMonth(end.getUTCMonth() + 1)
  if (!(now > start && now < end) || now - start < 3600000) return null
  return Math.round((row.bytes * (end - start)) / (now - start))
}

// Test allocation only. No media capture, no GPU session and no remote peer.
export async function probeRelay(iceServers, timeout = 2500) {
  if (!iceServers?.length || typeof RTCPeerConnection === 'undefined') return false
  let peer, timer
  try {
    peer = new RTCPeerConnection({ iceServers, iceTransportPolicy: 'relay' })
    const result = new Promise((resolve) => {
      timer = setTimeout(() => resolve(false), timeout)
      peer.onicecandidate = ({ candidate }) => {
        if (!candidate) resolve(false)
        else if (candidate.type === 'relay' || candidate.candidate?.includes(' typ relay '))
          resolve(true)
      }
    })
    peer.createDataChannel('probe')
    const gather = peer
      .createOffer()
      .then((offer) => peer.setLocalDescription(offer))
      .then(() => result)
    return await Promise.race([gather, result])
  } catch {
    return false
  } finally {
    clearTimeout(timer)
    peer?.close()
  }
}

// Account for counter resets and missing stats after a transport change.
export function counterDelay(report, previous, duration, count) {
  const frames = report[count] - previous?.[count]
  const seconds = report[duration] - previous?.[duration]
  if (!(frames > 0) || !(seconds >= 0)) return null
  return Math.round((10000 * seconds) / frames) / 10
}
