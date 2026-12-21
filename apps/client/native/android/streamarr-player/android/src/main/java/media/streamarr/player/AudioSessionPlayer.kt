package media.streamarr.player

import android.graphics.Bitmap
import android.os.Looper
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.SimpleBasePlayer
import androidx.media3.common.util.UnstableApi
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import org.json.JSONObject

internal data class AudioProgress(
    val durationMs: Long,
    val positionMs: Long,
    val speed: Float,
) {
    companion object {
        fun read(data: JSONObject): AudioProgress {
            fun millis(name: String): Long {
                val value = data.optDouble(name, 0.0)
                if (!value.isFinite() || value <= 0) return 0
                // Media3 stores the duration in microseconds.
                return (value * 1000).toLong().coerceAtMost(Long.MAX_VALUE / 1000)
            }
            val duration = millis("duration")
            val speed = data.optDouble("speed", 1.0).takeIf { it.isFinite() && it in 0.1..8.0 } ?: 1.0
            return AudioProgress(
                duration,
                millis("position").coerceAtMost(if (duration > 0) duration else Long.MAX_VALUE),
                speed.toFloat(),
            )
        }
    }
}

/**
 * A transport for the audio element that already owns the stream. Media3 gets
 * the current item and the available controls, never a second decoder or queue.
 */
@androidx.annotation.OptIn(UnstableApi::class)
internal class AudioSessionPlayer(
    private val command: (String, String, Double?) -> Unit,
) : SimpleBasePlayer(Looper.getMainLooper()) {
    private var snapshot = State.Builder().build()
    private var key = ""
    private var item: MediaItem? = null
    internal var cover: Bitmap? = null
        private set
    val controls = PlaybackNavigation(this) { event, _ ->
        when (event) {
            "nextItem" -> send("next")
            "previousItem" -> send("previous")
        }
    }

    fun update(data: JSONObject) {
        val id = data.getString("key")
        if (key != id) {
            key = id
            item = null
            cover = null
        }
        val previous = item?.mediaMetadata
        var image = previous?.artworkData
        if (data.has("art")) {
            image = GameSessions.previewBytes(data.optString("art"))
            cover = image?.let { android.graphics.BitmapFactory.decodeByteArray(it, 0, it.size) }
        }
        val progress = AudioProgress.read(data)
        val title = data.optString("title").ifBlank { "Streamarr" }
        val artist = data.optString("artist")
        val album = data.optString("album")
        val type = if (data.optBoolean("book")) MediaMetadata.MEDIA_TYPE_AUDIO_BOOK_CHAPTER else MediaMetadata.MEDIA_TYPE_MUSIC
        // Avoid cloning the cover for every position update.
        if (previous == null || data.has("art") || previous.title != title || previous.artist != artist ||
            previous.albumTitle != album || previous.mediaType != type) {
            val metadata = MediaMetadata.Builder()
                .setTitle(title)
                .setArtist(artist)
                .setAlbumTitle(album)
                .setMediaType(type)
                .apply { image?.let { setArtworkData(it, MediaMetadata.PICTURE_TYPE_FRONT_COVER) } }
                .build()
            item = MediaItem.Builder().setMediaId(key).setMediaMetadata(metadata).build()
        }
        val current = checkNotNull(item)
        val seekable = progress.durationMs > 0
        val window = MediaItemData.Builder(key)
            .setMediaItem(current)
            .setMediaMetadata(current.mediaMetadata)
            .setDurationUs(if (seekable) progress.durationMs * 1000 else C.TIME_UNSET)
            .setIsSeekable(seekable)
            .build()
        controls.update(data)
        val commands = Player.Commands.Builder()
            .addAll(
                Player.COMMAND_GET_CURRENT_MEDIA_ITEM, Player.COMMAND_GET_TIMELINE,
                Player.COMMAND_GET_METADATA, Player.COMMAND_GET_AUDIO_ATTRIBUTES,
                Player.COMMAND_PLAY_PAUSE, Player.COMMAND_STOP, Player.COMMAND_RELEASE,
            )
            .addIf(Player.COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM, seekable)
            .addIf(Player.COMMAND_SEEK_TO_PREVIOUS, data.optBoolean("previous"))
            .addIf(Player.COMMAND_SEEK_TO_NEXT, data.optBoolean("next"))
            .build()
        snapshot = State.Builder()
            .setAvailableCommands(commands)
            .setPlaylist(listOf(window))
            .setCurrentMediaItemIndex(0)
            .setContentPositionMs(progress.positionMs)
            .setPlaybackParameters(PlaybackParameters(progress.speed))
            .setPlaybackState(if (data.optBoolean("buffering")) Player.STATE_BUFFERING else Player.STATE_READY)
            .setPlayWhenReady(data.optBoolean("playing"), Player.PLAY_WHEN_READY_CHANGE_REASON_USER_REQUEST)
            .build()
        invalidateState()
    }

    override fun getState(): State = snapshot

    private fun send(name: String, seconds: Double? = null): ListenableFuture<*> {
        if (key.isNotEmpty()) command(key, name, seconds)
        return Futures.immediateVoidFuture()
    }

    override fun handleSetPlayWhenReady(playWhenReady: Boolean) =
        send(if (playWhenReady) "resume" else "pause")

    override fun handleSeek(mediaItemIndex: Int, positionMs: Long, seekCommand: Int) =
        send("seek", positionMs.coerceAtLeast(0) / 1000.0)

    override fun handleStop() = send("stop")

    override fun handleRelease(): ListenableFuture<*> {
        key = ""
        item = null
        cover = null
        snapshot = State.Builder().build()
        return Futures.immediateVoidFuture()
    }
}
