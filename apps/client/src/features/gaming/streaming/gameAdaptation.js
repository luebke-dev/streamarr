// Evaluate one usable sample without changing the source game or transport.
export const scales = [100, 80, 67, 50]

export function adaptVideo(
  { report, quality, rtt, minRtt, loss, progressing, remotePath, target, native, hidden },
  { bad, healthy, pressure, stable, targetFps, scaleIndex },
) {
  const delayed = rtt > Math.max(80, minRtt + 45) || report.jitterMs > 30
  // Allow 20% decoder headroom and ignore slow source cadence by itself.
  const decoding =
    report.decode > Math.min(33, 1200 / targetFps) &&
    report.fps > 0 &&
    report.fps < targetFps * 0.85
  const saturated =
    report.availableMbps > 0 &&
    report.availableMbps < target * 0.8 &&
    report.mbps >= report.availableMbps * 0.75 &&
    report.mbps <= report.availableMbps * 1.2 &&
    (loss >= 0.5 || report.jitterMs > 15 || rtt > minRtt + 25)
  const strained = delayed || decoding || saturated
  // Delay from distance or a slow decoder cannot always be fixed by
  // reducing bitrate. Bound those reductions unless loss confirms congestion.
  const reduce =
    loss >= 2 || saturated || (strained && target > (remotePath ? 5 : quality.bitrate * 0.35))
  bad = reduce ? bad + 1 : 0
  // An encoder still sending packets while the decoder is frozen
  // is not evidence that the bitrate can increase.
  healthy = !hidden && !strained && loss < 0.5 && progressing ? healthy + 1 : 0
  // Rate control gets the first chance. Change pacing only after five
  // consecutive stressed reports and recover one step per six clean reports.
  const highRate = native && targetFps > 60
  const struggling = decoding || loss >= 8 || ((strained || loss >= 2) && (highRate || target <= 6))
  pressure = struggling && !hidden ? pressure + 1 : 0
  stable = progressing && !hidden && !strained && loss < 1 ? stable + 1 : 0
  // At high refresh rates reduce the peer to 90/60 before sacrificing
  // resolution. The shared game keeps its original size and frame rate.
  if (!highRate && quality.dynamicResolution && pressure >= 5 && scaleIndex < scales.length - 1) {
    scaleIndex++
    pressure = stable = 0
  } else if (scaleIndex && targetFps === quality.fps && stable >= 12) {
    scaleIndex--
    pressure = stable = 0
  } else if (pressure >= 5 || (stable >= 6 && targetFps < quality.fps)) {
    const cap = quality.fps
    const steps = [15, 20, 24, 30, 45, 60, 90, 120, 144, 165, 180, 240]
    targetFps =
      pressure >= 5
        ? (steps.filter((step) => step < targetFps).pop() ?? targetFps)
        : Math.min(cap, steps.find((step) => step > targetFps) ?? cap)
    pressure = stable = 0
  }
  return { reduce, strained, bad, healthy, pressure, stable, targetFps, scaleIndex }
}
