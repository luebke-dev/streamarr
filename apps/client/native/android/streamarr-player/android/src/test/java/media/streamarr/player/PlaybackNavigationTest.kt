package media.streamarr.player

import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import java.lang.reflect.Proxy
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

@androidx.annotation.OptIn(UnstableApi::class)
class PlaybackNavigationTest {
    private val actions = mutableListOf<String>()
    private val source = Proxy.newProxyInstance(
        Player::class.java.classLoader, arrayOf(Player::class.java),
    ) { _, method, args ->
        when (method.name) {
            "isCommandAvailable" -> true
            "seekForward" -> actions.add("seekForward").let { null }
            else -> error("Unexpected call to the single-item player: ${method.name} $args")
        }
    } as Player
    private val controls = PlaybackNavigation(source) { event, _ -> actions.add(event) }

    @Test fun onlyAvailableDirectionsCanChangeItems() {
        fun check(previous: Boolean, next: Boolean) {
            controls.update(JSONObject().put("previous", previous).put("next", next))
            assertEquals(previous, controls.isCommandAvailable(Player.COMMAND_SEEK_TO_PREVIOUS))
            assertEquals(next, controls.isCommandAvailable(Player.COMMAND_SEEK_TO_NEXT))
            controls.seekToPrevious()
            controls.seekToNext()
        }
        check(false, true)
        check(true, true)
        check(true, false)
        assertEquals(listOf("nextItem", "previousItem", "nextItem", "previousItem"), actions)
    }

    @Test fun aMovieClearsNavigationButRetainsNormalSeeking() {
        controls.update(JSONObject().put("next", true))
        controls.update(null)
        assertFalse(controls.isCommandAvailable(Player.COMMAND_SEEK_TO_PREVIOUS))
        assertFalse(controls.isCommandAvailable(Player.COMMAND_SEEK_TO_NEXT))
        controls.seekToPrevious()
        controls.seekToNext()
        assertTrue(controls.isCommandAvailable(Player.COMMAND_SEEK_FORWARD))
        controls.seekForward()
        assertEquals(listOf("seekForward"), actions)
    }
}
