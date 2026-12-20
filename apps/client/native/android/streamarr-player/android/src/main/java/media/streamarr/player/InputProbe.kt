package media.streamarr.player

import android.graphics.Bitmap
import org.json.JSONObject
import org.webrtc.SurfaceViewRenderer
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs

/** One-shot estimate from Android input dispatch to visible change in the EGL
 * image. Only enabled from diagnostics. Samples stay in memory on this device. */
internal class InputProbe {
    private val armedAt = android.os.SystemClock.uptimeMillis()
    private val deadline = System.nanoTime() + 10_000_000_000L
    @Volatile var dispatchMs: Long? = null
        private set
    private val pending = AtomicBoolean()
    private var reference: IntArray? = null
    @Volatile private var stable = 0
    @Volatile private var sent = 0L
    @Volatile private var elapsed = 0L

    fun result(): String {
        if (elapsed > 0) return elapsed.toString()
        val now = System.nanoTime()
        return when {
            now > deadline || (sent != 0L && now - sent > 750_000_000L) -> "expired"
            sent != 0L -> "waiting"
            stable >= 4 -> "ready"
            else -> "still"
        }
    }

    fun input(message: String, eventTime: Long) {
        if (result() != "ready") return
        val data = runCatching { JSONObject(message) }.getOrNull() ?: return
        val action = when (data.optString("type")) {
            "gamepadaxis" -> abs(data.optDouble("value", 0.0)) > 0.1
            "gamepadbutton" -> data.optBoolean("pressed")
            else -> false
        }
        if (action) {
            // Physical pads carry the Android event time through the WebView.
            // Exclude stale snapshots on reconnect and keep touch measurements
            // relative to the native send when there is no hardware timestamp.
            val now = android.os.SystemClock.uptimeMillis()
            if (eventTime > 0 && eventTime >= armedAt && now - eventTime in 0L..250L)
                dispatchMs = now - eventTime
            sent = System.nanoTime()
        }
    }

    fun sample(surface: SurfaceViewRenderer) {
        if (elapsed != 0L || System.nanoTime() > deadline || result() == "expired") return
        if (!pending.compareAndSet(false, true)) return
        surface.addFrameListener({ bitmap ->
            try {
                if (bitmap != null) compare(bitmap)
            } finally {
                bitmap?.recycle()
                pending.set(false)
            }
        }, 0.025f)
    }

    private fun compare(bitmap: Bitmap) {
        val now = System.nanoTime()
        val w = bitmap.width
        val h = bitmap.height
        val pixels = IntArray(w * h)
        bitmap.getPixels(pixels, 0, w, 0, 0, w, h)
        val prev = reference
        if (prev == null || prev.size != pixels.size) {
            reference = pixels
            stable = 0
            return
        }
        var changes = 0
        for (i in pixels.indices) {
            if (abs(((prev[i] shr 8) and 255) - ((pixels[i] shr 8) and 255)) > 12) changes++
        }
        val start = sent
        if (start == 0L) {
            reference = pixels
            stable = if (changes * 100 < pixels.size * 3) stable + 1 else 0
        } else if (now > start && now - start <= 750_000_000L && changes * 100 >= pixels.size * 5) {
            elapsed = ((now - start) / 1_000_000).coerceAtLeast(1) + (dispatchMs ?: 0L)
            reference = null
        }
    }
}
