package media.streamarr.player

import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import org.json.JSONObject

/**
 * Media3 has one playable URL. Keep its own transport buttons, but let Streamarr
 * resolve each adjacent item and its playback session when the user requests it.
 */
@androidx.annotation.OptIn(UnstableApi::class)
internal class PlaybackNavigation(
    source: Player,
    private val action: (String, Int) -> Unit,
) : ForwardingPlayer(source) {
    private var previous = false
    private var next = false

    fun update(items: JSONObject?) {
        previous = items?.optBoolean("previous") == true
        next = items?.optBoolean("next") == true
    }

    override fun isCommandAvailable(command: Int): Boolean = when (command) {
        Player.COMMAND_SEEK_TO_PREVIOUS -> previous
        Player.COMMAND_SEEK_TO_NEXT -> next
        else -> super.isCommandAvailable(command)
    }

    override fun getAvailableCommands(): Player.Commands = super.getAvailableCommands().buildUpon()
        .removeAll(Player.COMMAND_SEEK_TO_PREVIOUS, Player.COMMAND_SEEK_TO_NEXT)
        .addIf(Player.COMMAND_SEEK_TO_PREVIOUS, previous)
        .addIf(Player.COMMAND_SEEK_TO_NEXT, next)
        .build()

    override fun seekToPrevious() {
        if (previous) action("previousItem", 0)
    }

    override fun seekToNext() {
        if (next) action("nextItem", 0)
    }
}
