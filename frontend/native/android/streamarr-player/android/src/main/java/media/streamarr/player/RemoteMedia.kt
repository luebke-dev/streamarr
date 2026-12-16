package media.streamarr.player

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.media.MediaMetadata
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.Handler
import android.os.Looper
import org.json.JSONObject

/** A remote transport only. No local player, audio focus or second stream. */
internal object RemoteMedia {
    private const val id = 48653
    private const val channel = "remote_playback"
    private val handler = Handler(Looper.getMainLooper())
    private var session: MediaSession? = null
    private var target = ""
    private var metadata = ""

    fun clear(c: Context) {
        session?.release()
        session = null
        target = ""
        metadata = ""
        c.getSystemService(NotificationManager::class.java).cancel(id)
    }

    fun update(c: Context, data: JSONObject) {
        val device = data.optString("device")
        val owner = data.optString("owner")
        if (device.isBlank() || owner.isBlank()) return clear(c)
        val key = "$owner/$device"
        if (key != target) clear(c)
        val manager = c.getSystemService(NotificationManager::class.java)
        val controller = session ?: MediaSession(c, "Streamarr remote").also {
            session = it
            target = key
            manager.createNotificationChannel(NotificationChannel(channel, "Streamarr Remote", NotificationManager.IMPORTANCE_LOW))
            it.setCallback(object : MediaSession.Callback() {
                private fun send(command: String, seconds: Long? = null) {
                    if (target == key) GameSessions.remote(c, owner, device, command, seconds)
                }
                override fun onPlay() = send("resume")
                override fun onPause() = send("pause")
                override fun onSkipToNext() = send("next")
                override fun onSkipToPrevious() = send("previous")
                override fun onSeekTo(pos: Long) = send("seek", pos.coerceAtLeast(0) / 1000)
            }, handler)
            it.isActive = true
        }
        val title = data.optString("title")
        val name = data.optString("name")
        val duration = data.optLong("duration") * 1000
        val playing = data.optBoolean("playing")
        val commands = data.optJSONArray("commands")
        var actions = 0L
        for (i in 0 until (commands?.length() ?: 0)) {
            actions = actions or when (commands?.optString(i)) {
                "resume" -> PlaybackState.ACTION_PLAY
                "pause" -> PlaybackState.ACTION_PAUSE
                "next" -> PlaybackState.ACTION_SKIP_TO_NEXT
                "previous" -> PlaybackState.ACTION_SKIP_TO_PREVIOUS
                "seek" -> PlaybackState.ACTION_SEEK_TO
                else -> 0L
            }
        }
        controller.setPlaybackState(PlaybackState.Builder().setActions(actions)
            .setState(if (playing) PlaybackState.STATE_PLAYING else PlaybackState.STATE_PAUSED,
                data.optLong("position") * 1000, if (playing) 1f else 0f).build())
        val stamp = "$name/$title/$duration/$playing"
        if (metadata == stamp) return
        controller.setMetadata(MediaMetadata.Builder()
            .putString(MediaMetadata.METADATA_KEY_TITLE, title)
            .putString(MediaMetadata.METADATA_KEY_ARTIST, name)
            .putLong(MediaMetadata.METADATA_KEY_DURATION, duration).build())
        manager.notify(id, Notification.Builder(c, channel)
            .setSmallIcon(android.R.drawable.ic_media_play).setContentTitle(title).setContentText(name)
            .setOnlyAlertOnce(true).setOngoing(true)
            .setStyle(Notification.MediaStyle().setMediaSession(controller.sessionToken)).build())
        metadata = stamp
    }
}
