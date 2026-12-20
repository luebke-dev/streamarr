package media.streamarr.player

import android.content.Context
import android.media.MediaCodecList
import android.view.WindowManager
import androidx.media3.common.MimeTypes
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject

/**
 * What this device can actually decode, measured instead of assumed.
 *
 * The web build answers the same question with `navigator.mediaCapabilities`, which
 * describes a decoder the native path does not use. That is the mistake task 2.10 found on
 * the desktop (the webview's HDR answer described WebKitGTK, not the machine), and it is
 * worse on Android: the WebView's codec list is Chromium's, while Media3 decodes through
 * MediaCodec. Asking MediaCodec directly is the only answer that describes the decoder
 * that will run.
 *
 * The returned shape is the one `usePlay.js` already reads from the desktop shell, so the
 * server-side negotiation gets a truthful capability set without a platform branch:
 *
 *     { videoCodecs, audioCodecs, containers, maxResolution, supportsHdr, source }
 *
 * What this does *not* claim is HDR *playback* on an arbitrary screen. `supportsHdr` here
 * reports what the display advertises; Media3 only uses it when the device's decoder and
 * the panel agree, and the plan keeps HDR out of v1 until it is measured against a real
 * panel.
 */
object CapabilityProbe {

    /** Streamarr's codec vocabulary, derived from what `MediaCodecList` reports. */
    private val VIDEO_MIME_TO_CODEC = mapOf(
        MimeTypes.VIDEO_H264 to "h264",
        MimeTypes.VIDEO_H265 to "h265",
        MimeTypes.VIDEO_AV1 to "av1",
        MimeTypes.VIDEO_VP9 to "vp9",
        MimeTypes.VIDEO_MP4V to "mpeg4",
    )

    private val AUDIO_MIME_TO_CODEC = mapOf(
        MimeTypes.AUDIO_AAC to "aac",
        MimeTypes.AUDIO_OPUS to "opus",
        MimeTypes.AUDIO_MPEG to "mp3",
        MimeTypes.AUDIO_AC3 to "ac3",
        MimeTypes.AUDIO_E_AC3 to "eac3",
        MimeTypes.AUDIO_FLAC to "flac",
        MimeTypes.AUDIO_VORBIS to "vorbis",
        MimeTypes.AUDIO_RAW to "pcm",
    )

    /**
     * Containers Media3's extractors handle. Listed as what is *shipped*, not as what
     * exists: advertising `mkv` here promises that a Matroska file will be demuxed, and the
     * Matroska extractor is part of the exoplayer artifact this module depends on.
     */
    private val CONTAINERS = listOf("mp4", "mkv", "webm", "ts", "mp3", "flac", "ogg")

    fun snapshot(context: Context): JSObject {
        val video = linkedSetOf<String>()
        val audio = linkedSetOf<String>()

        // `REGULAR_CODECS` asks for decoders that are not hardware-accelerated only when a
        // hardware decoder does not exist — which is exactly the question "can this device
        // play it".

        val codecs = MediaCodecList(MediaCodecList.REGULAR_CODECS)
        for (info in codecs.codecInfos) {
            if (info.isEncoder) continue
            for (type in info.supportedTypes) {
                VIDEO_MIME_TO_CODEC[type]?.let { video.add(it) }
                AUDIO_MIME_TO_CODEC[type]?.let { audio.add(it) }
            }
        }

        val size = displaySize(context)
        return JSObject().apply {
            put("videoCodecs", strings(video))
            put("audioCodecs", strings(audio))
            put("containers", strings(CONTAINERS))
            // The label is what the play endpoint can act on.
            put("maxResolution", size?.let { resolutionLabel(it.first, it.second) })
            // The raw size is kept for the dialog and for bug reports: the label is coarse
            // (a 1440p phone reports "1080p"), and "which panel is this?" is a real question.
            put("displayResolution", size?.let { "${it.first}x${it.second}" })
            put("supportsHdr", displaySupportsHdr(context))
            // Which decoder this answer is about: the interface shows it in the playback
            // dialog, and a bug report can tell a measurement from a browser guess.
            put("source", "android")
        }
    }

    /** `JSArray` has no list constructor; building it explicitly keeps the order stable. */
    private fun strings(values: Collection<String>): JSArray {
        val array = JSArray()
        values.forEach { array.put(it) }
        return array
    }

    /**
     * Maps the panel's pixel size onto the label the server understands.
     *
     * The backend only recognises `480p`, `720p`, `1080p` and `4k` (see `RESOLUTION_ORDER`),
     * and the desktop shell sends exactly those. A value like `1080x2404` therefore does not
     * fail loudly — it falls out of the dict and the server silently uses its own default,
     * so the client's real limit is never applied. Measured by sending both forms.
     *
     * The short edge decides: a phone reports 1080x2404 in portrait, and what matters for a
     * 16:9 film is the 1080.
     */
    private fun resolutionLabel(widthPx: Int, heightPx: Int): String {
        val shortEdge = minOf(widthPx, heightPx)
        return when {
            shortEdge >= 2160 -> "4k"
            shortEdge >= 1080 -> "1080p"
            shortEdge >= 720 -> "720p"
            else -> "480p"
        }
    }

    /**
     * The panel's physical resolution, not the window's.
     *
     * Capabilities describe the device, and the window size changes with a split screen or
     * a rotation. The server uses this to decide whether to transcode down.
     */
    private fun displaySize(context: Context): Pair<Int, Int>? {
        val windowManager = context.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
            ?: return null
        @Suppress("DEPRECATION")
        // `getRealMetrics` is deprecated in favour of WindowMetrics on API 30+, but the
        // replacement needs an Activity, and this probe is also called outside a UI
        // binding. The values are identical for the question being asked.
        val display = windowManager.defaultDisplay ?: return null
        val metrics = android.util.DisplayMetrics()
        display.getRealMetrics(metrics)
        return metrics.widthPixels to metrics.heightPixels
    }

    /** Whether the display advertises any HDR type at all. */
    private fun displaySupportsHdr(context: Context): Boolean {
        val windowManager = context.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
            ?: return false
        @Suppress("DEPRECATION")
        val display = windowManager.defaultDisplay ?: return false
        return display.hdrCapabilities?.supportedHdrTypes?.isNotEmpty() == true
    }
}
