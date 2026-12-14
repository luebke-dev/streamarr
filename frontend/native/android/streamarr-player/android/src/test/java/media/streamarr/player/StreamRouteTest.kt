package media.streamarr.player

import org.junit.Assert.assertEquals
import org.junit.Test

class StreamRouteTest {
    private val local = "https://home.test/media"
    private val remote = "https://link.test"
    private val path = "/api/stream/session/clip.ts?token=a%2Bb%3D"
    private val route = StreamRoute("$local/api/stream/session/playlist.m3u8")

    @Test
    fun switchesBothWaysIncludingOldPlaylistSegments() {
        assertEquals(local + path, route.resolve(local + path))
        route.select(local, remote)
        assertEquals(remote + path, route.resolve(local + path))
        route.select(local, local)
        assertEquals(local + path, route.resolve(remote + path))
    }

    @Test
    fun ignoresOtherServersAndNonStreamRequests() {
        route.select(remote, remote)
        assertEquals(local + path, route.resolve(local + path))
        route.select(local, remote)
        for (url in listOf("https://other.test$path", "$local/api/system/ping", "file:///offline.mp4")) {
            assertEquals(url, route.resolve(url))
        }
    }
}
