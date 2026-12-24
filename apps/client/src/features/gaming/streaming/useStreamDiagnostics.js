import { computed, shallowRef, watch } from 'vue'
import { formatTime } from 'src/shared/composables/useMediaFormatters'
import { gameHealth } from '../sessions/gamePreferences'
import { pingLabel } from './gameDiagnostics'

// The native renderer reports presentation timing separately from the
// transport. Keep the adaptation sample alongside the rendered frames.
function desktopReport(state, sample, fallbackCodec) {
  const info = state.stats ?? {}
  const [width, height] = info.resolution ?? [state.width, state.height]
  return {
    resolution: width + '×' + height,
    frames: info.frames ?? 0,
    fps: Math.round(info.render_fps ?? info.fps ?? 0),
    rendered: info.rendered,
    decodedFps: Math.round(info.fps ?? 0),
    renderSkipped: info.render_skipped,
    renderMs: info.render_ms,
    frameP95: info.frame_p95,
    gapMs: info.gap_ms,
    inputMs: info.input_ms,
    gameGain: info.game_gain,
    inputProbe:
      info.input_result ?? [null, 'still', 'ready', 'waiting', 'expired'][info.input_probe],
    switching: info.switching,
    phone: info.battery,
    charging: info.charging,
    chargeUah: info.battery_remaining,
    estimatedMinutes: info.battery_minutes,
    battery: info.controller_battery,
    powerSave: info.power_save,
    captureMs: info.capture_ms,
    encodeMs: info.encode_ms,
    decodeTime: info.decode_ms?.toFixed(1) ?? '—',
    packetsLost: info.packets_lost ?? '—',
    codec: info.video_codec === 'h265' ? 'HEVC' : info.video_codec?.toUpperCase() || fallbackCodec,
    gccMbps: info.gcc_kbps ? info.gcc_kbps / 1000 : undefined,
    targetFps: sample?.targetFps,
    encoderScale: sample?.encoderScale,
    fastMotion: info.fast_motion,
    dmaBuf: info.dma_buf,
    colorMode: info.color_mode,
    loss: sample?.loss,
    stalled: sample?.stalled,
    reduced: sample?.reduced,
    target: sample?.target,
    mbps: info.mbps?.toFixed(1) ?? '—',
    rtt: info.rtt_ms,
    jitter: info.jitter_ms?.toFixed(1) ?? '—',
  }
}

// Collect the same session summary even when the overlay isn't mounted.
export function useStreamDiagnostics({ stream, interrupted, desktopState, fallbackCodec }) {
  const { streaming } = stream
  const desktop = Boolean(desktopState())
  const stats = computed(() => {
    const state = desktopState()
    const sample = stream.stats?.value
    const report = state ? desktopReport(state, sample, fallbackCodec) : sample
    return interrupted.value ? { ...report, fps: 0, rtt: 0, mbps: 0 } : report
  })

  const ping = computed(() => pingLabel(stats.value?.rtt))
  const latencyStages = computed(() => {
    const s = stats.value
    const ms = (n) => (Number.isFinite(n) ? n.toFixed(1) : null)
    return [
      { label: 'playPage.gameCapture', value: !interrupted.value ? ms(s?.captureMs) : null },
      { label: 'playPage.gameEncode', value: !interrupted.value ? ms(s?.encodeMs) : null },
      { label: 'playPage.gameNetworkRtt', value: ping.value },
      {
        label: 'playPage.gameDecode',
        value: !interrupted.value && s?.decodeTime > 0 ? s.decodeTime : null,
      },
    ]
  })
  const history = shallowRef([])
  let firstFrame,
    previousReport,
    bytes = 0,
    frames = 0,
    seconds = 0
  watch([stats, streaming, interrupted], ([sample]) => {
    if (!streaming.value || interrupted.value || !sample || (!desktop && document.hidden)) {
      previousReport = null
      return
    }
    const now = performance.now()
    if (firstFrame == null && (sample.frames || sample.fps)) firstFrame = now
    if (firstFrame == null) return
    const dt = previousReport == null ? 0 : (now - previousReport) / 1000
    previousReport = now
    if (dt > 0 && dt < 4) {
      seconds += dt
      frames += (Number(sample.fps) || 0) * dt
      if (desktop) bytes += (Number(sample.mbps) || 0) * dt * 125000
    }
    if (!desktop) bytes = sample.receivedBytes ?? sample.videoBytes ?? bytes
    if (history.value.length && now - history.value.at(-1).time < 800) return
    history.value = [
      ...history.value.filter((row) => now - row.time < 30000),
      {
        time: now,
        fps: sample.fps,
        rtt: sample.rtt,
        loss: sample.loss,
        mbps: sample.mbps,
      },
    ].slice(-30)
  })
  const charts = computed(() =>
    [
      ['fps', 'FPS', 60, '#6be3be'],
      ['rtt', 'ms', 80, '#8dcfff'],
      ['mbps', 'Mbit/s', 10, '#c1afff'],
      ['loss', '%', 2, '#ffc980'],
    ].map(([metric, unit, floor, color]) => {
      const rows = history.value
      const values = rows.map((row) => Number(row[metric]) || 0)
      const max = Math.max(floor, ...values)
      const points = values
        .map((value, i) =>
          [116 - ((rows.at(-1).time - rows[i].time) * 116) / 30000, 24 - (23 * value) / max].join(
            ',',
          ),
        )
        .join(' ')
      return {
        metric,
        color,
        points,
        label: metric === 'mbps' ? 'Bitrate' : metric.toUpperCase(),
        current: values.length
          ? values.at(-1).toFixed(metric === 'loss' || metric === 'mbps' ? 1 : 0) + ' ' + unit
          : '—',
      }
    }),
  )
  function summary() {
    if (firstFrame == null || !seconds) return
    return {
      duration: formatTime(Math.floor((performance.now() - firstFrame) / 1000)),
      fps: Math.round(stats.value?.averageFps ?? frames / seconds),
      bytes: Math.round(bytes),
    }
  }

  const health = computed(() => gameHealth(stats.value))
  return { stats, ping, health, summary, charts, latencyStages }
}
