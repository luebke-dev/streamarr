package media.streamarr.player

import org.webrtc.GlRectDrawer

/** Count completed GL draws, including hardware textures. No bitmap readback.
 * A draw is a renderer measurement, not a physical display presentation fence. */
internal class GameDrawer(private val frames: GameFrames) : GlRectDrawer() {
    override fun drawOes(id: Int, matrix: FloatArray, w: Int, h: Int, x: Int, y: Int, vw: Int, vh: Int) {
        super.drawOes(id, matrix, w, h, x, y, vw, vh)
        frames.drawn()
    }

    override fun drawRgb(id: Int, matrix: FloatArray, w: Int, h: Int, x: Int, y: Int, vw: Int, vh: Int) {
        super.drawRgb(id, matrix, w, h, x, y, vw, vh)
        frames.drawn()
    }

    override fun drawYuv(ids: IntArray, matrix: FloatArray, w: Int, h: Int, x: Int, y: Int, vw: Int, vh: Int) {
        super.drawYuv(ids, matrix, w, h, x, y, vw, vh)
        frames.drawn()
    }
}

internal class GameFrames {
    private var submitted = 0L
    private var rendered = 0L
    private var last = 0L
    private var interval = 0L

    @Synchronized fun lastIntervalMs(): Double? = interval.takeIf { it > 0 }?.div(1e6)
    private val intervals = LongArray(256)
    private var count = 0

    @Synchronized fun reset() {
        submitted = 0
        rendered = 0
        last = 0
        interval = 0
        count = 0
    }

    @Synchronized fun submit() { submitted++ }

    @Synchronized fun drawn(now: Long = System.nanoTime()) {
        rendered++
        if (last != 0L) {
            interval = now - last
            intervals[count++ % intervals.size] = interval
        }
        last = now
    }

    data class Sample(val rendered: Long, val skipped: Long, val p95: Double?)

    @Synchronized fun sample(): Sample {
        val n = minOf(count, intervals.size)
        val sorted = intervals.copyOf(n).also { it.sort() }
        count = 0
        // One frame can be rendering and one queued in EglRenderer.
        return Sample(rendered, (submitted - rendered - 2).coerceAtLeast(0),
            if (n == 0) null else sorted[(95 * n - 1) / 100] / 1e6)
    }
}
