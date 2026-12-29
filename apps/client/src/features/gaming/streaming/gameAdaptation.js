// Evaluate one usable sample without changing the source game or transport.
export const scales = [100, 80, 67, 50]
const fpsSteps = [15, 20, 24, 30, 45, 60, 90, 120, 144, 165, 180, 240]

function decoderOverBudget(report, fps) {
  // Allow 20% decoder headroom and ignore slow source cadence by itself.
  return report.decode > Math.min(33, 1200 / fps) && report.fps > 0 && report.fps < fps * 0.85
}

export function adaptVideo(
  { report, quality, rtt, minRtt, loss, progressing, remotePath, target, native, hidden },
  { bad, healthy, pressure, stable, targetFps, scaleIndex },
) {
  const delayed = rtt > Math.max(80, minRtt + 45) || report.jitterMs > 30
  const decoding = decoderOverBudget(report, targetFps)
  const highRate = native && targetFps > 60
  const saturated =
    report.availableMbps > 0 &&
    report.availableMbps < target * 0.8 &&
    report.mbps >= report.availableMbps * 0.75 &&
    report.mbps <= report.availableMbps * 1.2 &&
    (loss >= 0.5 || report.jitterMs > 15 || rtt > minRtt + 25)
  const strained = delayed || decoding || saturated
  // At high refresh rates let pacing handle decoder pressure. Cutting the
  // bitrate as well loses detail during motion even on a clean connection.
  const reduce =
    loss >= 2 ||
    saturated ||
    ((delayed || (decoding && !highRate)) && target > (remotePath ? 5 : quality.bitrate * 0.35))
  bad = reduce ? bad + 1 : 0
  // An encoder still sending packets while the decoder is frozen
  // is not evidence that the bitrate can increase.
  healthy = !hidden && !strained && loss < 0.5 && progressing ? healthy + 1 : 0
  // Change pacing only after five stressed reports. Six clean reports at
  // 90 FPS do not justify a return to 120 if decoding still takes too long.
  const struggling = decoding || loss >= 8 || ((strained || loss >= 2) && (highRate || target <= 6))
  pressure = struggling && !hidden ? pressure + 1 : 0
  const cap = quality.fps
  const nextFps = Math.min(cap, fpsSteps.find((step) => step > targetFps) ?? cap)
  const canRaiseFps =
    targetFps < cap && (!native || nextFps <= 60 || !decoderOverBudget(report, nextFps))
  // Recover detail at a sustainable frame rate if the faster step is still out of reach.
  const canRecover = canRaiseFps || scaleIndex > 0
  stable = progressing && !hidden && !strained && canRecover && loss < 1 ? stable + 1 : 0
  // At high refresh rates reduce the peer to 90/60 before sacrificing
  // resolution. The shared game keeps its original size and frame rate.
  if (!highRate && quality.dynamicResolution && pressure >= 5 && scaleIndex < scales.length - 1) {
    scaleIndex++
    pressure = stable = 0
  } else if (scaleIndex && !canRaiseFps && stable >= 12) {
    scaleIndex--
    pressure = stable = 0
  } else if (pressure >= 5 || (stable >= 6 && canRaiseFps)) {
    targetFps =
      pressure >= 5 ? (fpsSteps.filter((step) => step < targetFps).pop() ?? targetFps) : nextFps
    pressure = stable = 0
  }
  return { reduce, strained, bad, healthy, pressure, stable, targetFps, scaleIndex }
}
