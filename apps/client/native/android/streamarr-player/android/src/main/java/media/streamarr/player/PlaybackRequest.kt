package media.streamarr.player

import androidx.media3.common.MimeTypes
import com.getcapacitor.JSObject

/**
 * One playback, as the web layer hands it over.
 *
 * The interface resolves the stream (`/api/v1/play/{id}` → direct file or HLS playlist) and
 * passes the result here; this side does not talk to the play endpoint. That is the
 * `negotiation: 'ui'` decision: the
 * device identity, the tokens and the server URL all live in the web layer, and a second
 * implementation of the negotiation in Kotlin would be a third copy of the same rules (
 * the desktop's Rust is the second) with no way to keep them honest.
 *
 * The field names are the contract. They are the same keys the desktop shell returns in its
 * `player:started` payload, so `useNativePlayback`'s reducer needs no Android branch.
 */
data class PlaybackRequest(
    /** Resolved stream URL: `/api/v1/stream/file?token=…` or `/api/v1/stream/{id}/playlist.m3u8`. */
    val url: String,
    /**
     * HTTP headers for every request the player makes — in practice the stream token.
     *
     * Required, not optional: the HLS *playlist* URL carries `?token=…`, but the segment URLs
     * inside it are relative and carry nothing, so without this header the playlist parses
     * (a duration appears) and then the first segment answers 401. The web player has always
     * done this through the HLS plugin's `xhr.beforeRequest`; a native client has to be told
     * explicitly.
     */
    val headers: Map<String, String>,
    /** Container/stream type, inferred from the URL when the web layer does not name it. */
    val mimeType: String,
    /** Where to start, in seconds. The server's resume position or an explicit "start over". */
    val startPosition: Double,
    val title: String?,
    val artworkUrl: String?,
    val itemGuid: String?,
    val isLive: Boolean,
    /** Whether the server is re-encoding — shown in the interface, never inferred here. */
    val isTranscode: Boolean,
    /**
     * An external subtitle as a `data:` URL, already fetched by the web layer.
     *
     * Not a server URL: `/api/media/{guid}/subtitles/{id}/content` authenticates with the
     * *user* token, while the player's data source carries the *stream* token — one data source
     * cannot send two `Authorization` headers. Subtitles are small, so the web layer inlines the
     * text and the player reads it without a second credential path.
     */
    val subtitleDataUrl: String? = null,
    /** Subtitle language tag, for the track's label. */
    val subtitleLanguage: String? = null,
    /** Audio-relative index in a direct file, never an index into a remuxed stream. */
    val audioTrack: Int? = null,
    val audioLanguage: String? = null,
    val startPaused: Boolean = false,
    val gameOverlay: Boolean = false,
    val videoVolume: Float = 1f,
    /** Time already skipped by FFmpeg before the first HLS segment. */
    val streamOffset: Double = 0.0,
    val mediaDuration: Double = 0.0,
) {
    val localStartMs: Long
        get() = ((startPosition - streamOffset).coerceAtLeast(0.0) * 1000).toLong()

    /**
     * The `player:started` payload.
     *
     * `is_resuming` is derived, not reported by the server: a start position above zero on
     * a non-live stream *is* a resume, and the interface says so to the user.
     */
    fun summary(): JSObject = JSObject().apply {
        put("item_guid", itemGuid)
        put("url", url)
        put("mime_type", mimeType)
        put("start_position", startPosition)
        put("is_resuming", !isLive && startPosition > 0.5)
        put("is_transcode", isTranscode)
        // No notice list: the desktop's notices describe mpv decisions (an address pin, a
        // fallback voice track). Media3 has none of those to report, and inventing empty
        // notices would make the interface claim a check that never ran.
        put("notices", com.getcapacitor.JSArray())
    }

    companion object {
        /**
         * Reads a request from the bridge, or `null` when there is nothing to play.
         *
         * A missing URL is not repaired here. Guessing one would mean playing whatever the
         * guess resolves to, and the user would see the wrong thing rather than an error.
         */
        fun from(source: JSObject): PlaybackRequest? {
            val url = source.optString("url", "").takeIf { it.isNotBlank() } ?: return null

            val declared = source.optString("mimeType", "").takeIf { it.isNotBlank() }
            val mimeType = declared ?: inferMimeType(url)

            return PlaybackRequest(
                url = url,
                headers = readHeaders(source),
                subtitleDataUrl = source.optString("subtitleDataUrl", "").takeIf { it.isNotBlank() },
                subtitleLanguage = source.optString("subtitleLanguage", "").takeIf { it.isNotBlank() },
                mimeType = mimeType,
                startPosition = source.optDouble("startPosition", 0.0).coerceAtLeast(0.0),
                audioTrack = source.optInt("audioTrack", -1).takeIf { it >= 0 },
                audioLanguage = source.optString("audioLanguage", "").takeIf { it.isNotBlank() },
                startPaused = source.optBoolean("startPaused", false),
                gameOverlay = source.optBoolean("gameOverlay", false),
                videoVolume = source.optDouble("videoVolume", 1.0).coerceIn(0.0, 1.0).toFloat(),
                title = source.optString("title", "").takeIf { it.isNotBlank() },
                artworkUrl = source.optString("artworkUrl", "").takeIf { it.isNotBlank() },
                itemGuid = source.optString("itemGuid", "").takeIf { it.isNotBlank() },
                isLive = source.optBoolean("isLive", false),
                isTranscode = source.optBoolean("isTranscode", false),
                streamOffset = source.optDouble("streamOffset", 0.0).coerceAtLeast(0.0),
                mediaDuration = source.optDouble("mediaDuration", 0.0).coerceAtLeast(0.0),
            )
        }

        /**
         * Reads the header map the web layer passed in, dropping blank values.
         *
         * Blank values are dropped rather than forwarded: a `Authorization: ""` header is a
         * request the server rejects for a different reason than "no credentials", and the
         * error message would then name the wrong problem.
         */
        internal fun readHeaders(source: JSObject): Map<String, String> {
            val raw = source.optJSONObject("headers") ?: return emptyMap()
            val headers = LinkedHashMap<String, String>()
            for (key in raw.keys()) {
                val value = raw.optString(key, "")
                if (value.isNotBlank()) headers[key] = value
            }
            return headers
        }

        /**
         * Infers the stream type from the URL's path.
         *
         * Media3 does this itself inside `DefaultMediaSourceFactory`, but only to choose the
         * media source. The interface also shows *what* is playing, so the type is
         * materialised once and reported instead of being guessed twice.
         *
         * Deliberately **not** `Util.inferContentType(Uri.parse(url))`: that answer is
         * identical (the function only looks at the path) but it drags `android.net.Uri`
         * into the decision, which makes the whole parser untestable on the JVM — the one
         * place where a wrong guess is cheap to catch.
         */
        fun inferMimeType(url: String): String {
            val path = url.substringBefore('#').substringBefore('?')
            return when {
                path.endsWith(".m3u8", ignoreCase = true) -> MimeTypes.APPLICATION_M3U8
                path.endsWith(".mpd", ignoreCase = true) -> MimeTypes.APPLICATION_MPD
                path.endsWith(".ism", ignoreCase = true) -> MimeTypes.APPLICATION_SS
                else -> MimeTypes.VIDEO_MP4
            }
        }
    }
}
