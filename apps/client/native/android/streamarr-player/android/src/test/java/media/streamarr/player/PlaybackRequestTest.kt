package media.streamarr.player

import androidx.media3.common.MimeTypes
import com.getcapacitor.JSObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * The request parser: the one place where a mistake produces a wrong *film* rather than an
 * error message.
 *
 * Pure JVM. Nothing here touches a codec, a surface or the bridge, which is why it can run
 * in CI on a machine without a device or an emulator — the alternative would be testing the
 * parser by installing an APK and watching a screen.
 */
class PlaybackRequestTest {
    @Test
    fun `direct audio keeps the file index including zero and its language`() {
        val data = JSObject().put("url", "https://example.test/episode")
        assertNull(PlaybackRequest.from(data)!!.audioTrack)
        assertNull(PlaybackRequest.from(data.put("audioTrack", -1))!!.audioTrack)
        for (index in listOf(0, 4)) {
            val request = PlaybackRequest.from(data.put("audioTrack", index).put("audioLanguage", "de"))!!
            assertEquals(index, request.audioTrack)
            assertEquals("de", request.audioLanguage)
        }
    }

    @Test
    fun `PiP volume is bounded and defaults to full volume`() {
        val data = JSObject().put("url", "https://example.test/episode").put("gameOverlay", true)
        assertEquals(1f, PlaybackRequest.from(data)!!.videoVolume, 0f)
        for ((value, expected) in listOf(-1.0 to 0f, 0.35 to 0.35f, 2.0 to 1f)) {
            assertEquals(expected, PlaybackRequest.from(data.put("videoVolume", value))!!.videoVolume, 0f)
        }
    }

    @Test
    fun `resume seeks only the part not already skipped by the server`() {
        val request = requireNotNull(PlaybackRequest.from(
            JSObject().put("url", "https://example.test/playlist.m3u8")
                .put("startPosition", 183.0)
                .put("streamOffset", 183.0)
                .put("mediaDuration", 2700.0),
        ))
        assertEquals(0L, request.localStartMs)
        assertEquals(2700.0, request.mediaDuration, 0.0)
        assertEquals(3000L, request.copy(streamOffset = 180.0).localStartMs)
        assertEquals(183000L, request.copy(streamOffset = 0.0).localStartMs)
    }


    @Test
    fun `a request without a url is refused instead of repaired`() {
        // Guessing a URL would play whatever the guess resolves to; the user would see the
        // wrong item instead of an error.
        assertNull(PlaybackRequest.from(JSObject()))
        assertNull(PlaybackRequest.from(JSObject().put("url", "   ")))
    }

    @Test
    fun `hls playlists are recognised without a declared mime type`() {
        // The URL a transcode session returns; if this were reported as video/mp4 the
        // interface would label a live transcode as a finished file.
        val request = PlaybackRequest.from(
            JSObject().put("url", "https://srv/api/v1/stream/abc/playlist.m3u8?token=t"),
        )

        assertEquals(MimeTypes.APPLICATION_M3U8, request?.mimeType)
    }

    @Test
    fun `a declared mime type wins over the guess`() {
        val request = PlaybackRequest.from(
            JSObject()
                .put("url", "https://srv/api/v1/stream/file?token=t")
                .put("mimeType", "video/x-matroska"),
        )

        assertEquals("video/x-matroska", request?.mimeType)
    }

    @Test
    fun `a plain file url is treated as progressive mp4`() {
        val request = PlaybackRequest.from(
            JSObject().put("url", "https://srv/api/v1/stream/file?token=t"),
        )

        assertEquals(MimeTypes.VIDEO_MP4, request?.mimeType)
    }

    @Test
    fun `a negative start position is clamped to zero`() {
        // A negative seek would be rejected by the player and look like a broken resume.
        val request = PlaybackRequest.from(
            JSObject()
                .put("url", "https://srv/api/v1/stream/file?token=t")
                .put("startPosition", -12.5),
        )

        assertEquals(0.0, request?.startPosition ?: -1.0, 0.0001)
    }

    @Test
    fun `resuming is derived from the start position, and never on a live stream`() {
        val resumed = PlaybackRequest.from(
            JSObject()
                .put("url", "https://srv/api/v1/stream/file?token=t")
                .put("startPosition", 90.0),
        )
        // `getBool` returns a nullable Boolean, so this is compared as a value: `assertTrue`
        // takes a primitive and would not compile against `Boolean?` — which is how this was
        // found, in the unit test rather than on a device.
        assertEquals(true, resumed!!.summary().getBool("is_resuming"))

        // A live stream that starts at 90 s is not "resumed" — it is 90 s into a broadcast.
        val live = PlaybackRequest.from(
            JSObject()
                .put("url", "https://srv/api/v1/stream/file?token=t")
                .put("startPosition", 90.0)
                .put("isLive", true),
        )
        assertEquals(false, live!!.summary().getBool("is_resuming"))
    }

    @Test
    fun `the summary uses the same keys the desktop shell emits`() {
        // One reducer in the interface, two shells: a renamed key here would silently stop
        // the UI from showing that a playback resumed.
        val summary = PlaybackRequest.from(
            JSObject()
                .put("url", "https://srv/api/v1/stream/file?token=t")
                .put("itemGuid", "abc")
                .put("startPosition", 42.0)
                .put("isTranscode", true),
        )!!.summary()

        assertEquals("abc", summary.getString("item_guid"))
        assertEquals(42.0, summary.getDouble("start_position"), 0.0001)
        assertEquals(true, summary.getBool("is_transcode"))
        // Notices stay empty: Media3 has no decisions to report, and empty notices would
        // make the interface claim a check that never ran.
        assertEquals(0, summary.getJSONArray("notices").length())
    }
}
