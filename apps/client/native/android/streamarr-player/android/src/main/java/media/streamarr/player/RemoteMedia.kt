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
    private val cards = mutableMapOf<String, Card>()

    fun clear(c: Context) {
        cards.values.forEach { it.release() }
        cards.clear()
        removeStale(c)
    }

    private fun removeStale(c: Context) {
        val manager = c.getSystemService(NotificationManager::class.java)
        for (notice in manager.activeNotifications) {
            if (notice.id == id && notice.tag !in cards.keys) manager.cancel(notice.tag, id)
        }
    }

    var foreground = false
    var subscribed = false
    private var local = false
    private val kinds = setOf("movie", "episode", "audio", "song", "music", "audiobook", "audiobook_chapter")

    fun detach(c: Context) {
        foreground = false
        local = false
        if (!subscribed) clear(c)
    }

    fun update(c: Context, data: JSONObject, background: Boolean = false) {
        if (background && (foreground || local)) return
        if (!background) local = data.optBoolean("localPlayback")
        if (local || PlaybackHolder.player != null || PlaybackHolder.audio != null) return clear(c)
        val rows = data.optJSONArray("sessions") ?: return clear(c)
        val active = mutableSetOf<String>()
        for (index in 0 until rows.length()) {
            val row = rows.optJSONObject(index) ?: continue
            val device = row.optString("device")
            val owner = row.optString("owner")
            if (device.isBlank() || owner.isBlank() || row.optString("kind") !in kinds ||
                row.optString("guid").isBlank()) continue
            val key = "$owner/$device"
            active.add(key)
            cards.getOrPut(key) { Card(key, owner, device) }.update(c, row)
        }
        for (key in cards.keys - active) cards.remove(key)?.release()
        removeStale(c)
    }

    private class Card(val key: String, val owner: String, val device: String) {
        private var session: MediaSession? = null
        private var metadata = ""
        private var item = ""
        private var artwork: android.graphics.Bitmap? = null

        fun release() {
            session?.release()
            session = null
        }

        fun update(c: Context, data: JSONObject) {
            val manager = c.getSystemService(NotificationManager::class.java)
            val controller = session ?: MediaSession(c, "Streamarr remote").also {
                session = it
                manager.createNotificationChannel(NotificationChannel(channel, "Streamarr Remote", NotificationManager.IMPORTANCE_LOW))
                it.setCallback(object : MediaSession.Callback() {
                    private fun send(command: String, seconds: Long? = null) {
                        if (session != null) GameSessions.remote(c, owner, device, command, seconds)
                    }
                    override fun onPlay() = send("resume")
                    override fun onPause() = send("pause")
                    override fun onStop() = send("stop")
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
                    "stop" -> PlaybackState.ACTION_STOP
                    "next" -> PlaybackState.ACTION_SKIP_TO_NEXT
                    "previous" -> PlaybackState.ACTION_SKIP_TO_PREVIOUS
                    "seek" -> PlaybackState.ACTION_SEEK_TO
                    else -> 0L
                }
            }
            if (actions and PlaybackState.ACTION_PLAY != 0L && actions and PlaybackState.ACTION_PAUSE != 0L) {
                actions = actions or PlaybackState.ACTION_PLAY_PAUSE
            }
            controller.setPlaybackState(PlaybackState.Builder().setActions(actions)
                .setState(if (playing) PlaybackState.STATE_PLAYING else PlaybackState.STATE_PAUSED,
                    data.optLong("position") * 1000, if (playing) 1f else 0f).build())
            val guid = data.optString("guid")
            if (guid != item) {
                item = guid
                artwork = null
            }
            val encoded = data.optString("art")
            if (encoded.isNotEmpty()) {
                GameSessions.decodePreview(encoded)?.let {
                    artwork = it
                    metadata = ""
                }
            }
            val stamp = "$guid/$name/$title/$duration/$playing"
            if (metadata == stamp) return
            controller.setMetadata(MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, title)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, name)
                .putLong(MediaMetadata.METADATA_KEY_DURATION, duration)
                .apply {
                    artwork?.let {
                        putBitmap(MediaMetadata.METADATA_KEY_ART, it)
                        putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, it)
                    }
                }.build())
            manager.notify(key, id, Notification.Builder(c, channel)
                .setSmallIcon(android.R.drawable.ic_media_play).setContentTitle(title).setContentText(name)
                .apply { artwork?.let { setLargeIcon(it) } }
                .setOnlyAlertOnce(true).setOngoing(true).setVisibility(Notification.VISIBILITY_PRIVATE)
                .setStyle(Notification.MediaStyle().setMediaSession(controller.sessionToken)).build())
            metadata = stamp
        }
    }
}
