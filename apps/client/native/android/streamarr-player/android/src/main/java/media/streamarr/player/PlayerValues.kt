package media.streamarr.player

import kotlin.math.roundToInt

internal fun videoTrackLabel(width: Int, height: Int, bitrate: Int): String? =
    buildList {
        if (width > 0 && height > 0) add("$width × $height")
        if (bitrate > 0) add("${bitrate / 1000} kbit/s")
    }.joinToString(" · ").ifBlank { null }

internal fun volumeStep(percent: Double, maximum: Int): Int =
    (percent.coerceIn(0.0, 100.0) * maximum / 100.0).roundToInt()
