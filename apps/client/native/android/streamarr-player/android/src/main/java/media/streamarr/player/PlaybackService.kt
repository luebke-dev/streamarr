package media.streamarr.player

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.os.IBinder
import android.util.Log
import androidx.core.content.ContextCompat
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.MediaSession
import androidx.media3.ui.PlayerNotificationManager
import androidx.media3.ui.PlayerNotificationManager.MediaDescriptionAdapter
import androidx.media3.ui.PlayerNotificationManager.NotificationListener

/**
 * Foreground service that owns playback, so it survives the screen going off.
 *
 * # Why not `MediaSessionService`
 *
 * That was the plan, and it is the canonical shape — but its automatic notification did not
 * survive contact: `MediaNotificationManager` only posts when its own internal
 * `MediaController` already reports a non-empty timeline, and when the service starts that
 * controller is still connecting. Result on the device: no notification, therefore no
 * `startForeground`, therefore
 * `ForegroundServiceDidNotStartInTimeException` and the app was killed five seconds into
 * every playback. Measured, twice.
 *
 * So the notification is ours: `PlayerNotificationManager` builds it, this service posts it,
 * and the foreground call happens the moment it exists — no dependency on a race inside
 * Media3. The `MediaSession` stays, because it is what puts the controls on the lock screen
 * and routes headset buttons.
 *
 * # Why the player is created by the plugin and only *owned* here
 *
 * The video player owns its request headers. Music and audiobooks already have a
 * queue and decoder in the WebView, so they supply a Media3 transport instead.
 */
// `PlayerNotificationManager` is Media3's unstable API: usable, but its shape may change
// between minor versions. Opting in here keeps the intent visible.
@androidx.annotation.OptIn(UnstableApi::class)
class PlaybackService : Service() {
    private var session: MediaSession? = null
    private var notificationManager: PlayerNotificationManager? = null

    override fun onCreate() {
        super.onCreate()
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val player = PlaybackHolder.player ?: PlaybackHolder.audio?.controls
        if (player == null) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        if (session?.player !== player) {
            releaseSession()
            attach(player)
        }
        return if (player === PlaybackHolder.player) START_STICKY else START_NOT_STICKY
    }

    private fun attach(player: Player) {
        session = MediaSession.Builder(this, player)
            .setSessionActivity(openAppIntent())
            .build()
        PlaybackHolder.session = session

        val manager = PlayerNotificationManager.Builder(this, NOTIFICATION_ID, CHANNEL_ID)
            // A platform icon rather than media3's: the `media3_notification_small_icon` I first
            // reached for does not exist in media3-ui 1.7.1 (verified in the AAR's R.txt), and a
            // missing resource is a build failure, not a fallback.
            .setSmallIconResourceId(android.R.drawable.ic_media_play)
            .setMediaDescriptionAdapter(descriptionAdapter())
            // The listener belongs to the builder, not the manager (measured: the compiler is
            // the only honest source here). `onNotificationPosted` fires with the notification
            // in hand — that is the moment `startForegroundService` promised.
            .setNotificationListener(object : NotificationListener {
                override fun onNotificationPosted(
                    notificationId: Int,
                    notification: Notification,
                    ongoing: Boolean,
                ) {
                    if (session?.player === player) startForeground(notificationId, notification)
                }

                override fun onNotificationCancelled(notificationId: Int, dismissedByUser: Boolean) {
                    if (session?.player !== player) return
                    if (dismissedByUser && player === PlaybackHolder.audio?.controls) player.stop()
                    stopSelf()
                }
            })
            .build()

        if (player === PlaybackHolder.audio?.controls) {
            manager.setUseNextActionInCompactView(true)
            manager.setUsePreviousActionInCompactView(true)
        }
        // The platform token, not the support-lib one (`setMediaSessionToken` takes
        // `android.media.session.MediaSession$Token`, read out of the AAR). This is what puts the
        // transport controls on the lock screen and routes headset buttons through the session.
        session?.let { manager.setMediaSessionToken(it.platformToken) }
        notificationManager = manager
        manager.setPlayer(player)
        Log.i(TAG, "Wiedergabe-Dienst gestartet")
    }

    override fun onBind(intent: Intent?): IBinder? = null

    /**
     * Swiping the app away stops playback, but only if nothing is playing.
     *
     * A running film keeps its service: "app closed" and "stopped listening" are different
     * things, and a foreground service announcing silence is a bug.
     */
    override fun onTaskRemoved(rootIntent: Intent?) {
        val player = session?.player
        if (player == null || !player.playWhenReady || player.mediaItemCount == 0) {
            stopSelf()
        }
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        releaseSession()
        super.onDestroy()
    }

    private fun releaseSession() {
        // Clearing the old notification also calls its cancellation listener.
        // It must not stop a new session during an audio/video handoff.
        val previous = session
        session = null
        notificationManager?.setPlayer(null)
        notificationManager = null
        previous?.run {
            val owner = player
            if (PlaybackHolder.session === this) PlaybackHolder.session = null
            if (PlaybackHolder.player === owner) PlaybackHolder.player = null
            if (PlaybackHolder.audio?.controls === owner) PlaybackHolder.audio = null
            release()
            owner.release()
        }
    }

    private fun ensureChannel() {
        if (android.os.Build.VERSION.SDK_INT < 26) return
        val manager = getSystemService(NotificationManager::class.java) ?: return
        if (manager.getNotificationChannel(CHANNEL_ID) != null) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Wiedergabe",
            // Low: a running film must not buzz the phone on every track change.
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "Steuerung der laufenden Wiedergabe"
            setShowBadge(false)
            enableVibration(false)
            lightColor = Color.TRANSPARENT
        }
        manager.createNotificationChannel(channel)
    }

    private fun descriptionAdapter() = object : MediaDescriptionAdapter {
        override fun getCurrentContentTitle(player: Player): CharSequence =
            player.mediaMetadata.title ?: "Streamarr"

        override fun createCurrentContentIntent(player: Player): PendingIntent? = openAppIntent()

        override fun getCurrentContentText(player: Player): CharSequence? =
            player.mediaMetadata.artist?.takeIf { it.isNotBlank() } ?: player.mediaMetadata.albumTitle

        override fun getCurrentLargeIcon(
            player: Player,
            callback: PlayerNotificationManager.BitmapCallback,
        ): android.graphics.Bitmap? = PlaybackHolder.audio?.takeIf { it.controls === player }?.cover
    }

    private fun openAppIntent(): PendingIntent {
        val launch = packageManager.getLaunchIntentForPackage(packageName)
            ?: Intent(this, Class.forName("$packageName.MainActivity"))
        launch.flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        return PendingIntent.getActivity(
            this,
            0,
            launch,
            // Immutable: a mutable PendingIntent handed to the system is an invitation.
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
    }

    companion object {
        private const val TAG = "StreamarrPlayback"
        private const val NOTIFICATION_ID = 1001
        private const val CHANNEL_ID = "streamarr_playback"

        /** Starts the foreground service for an already-created player. */
        fun start(context: Context) {
            if (PlaybackHolder.player == null && PlaybackHolder.audio == null) return
            ContextCompat.startForegroundService(
                context,
                Intent(context, PlaybackService::class.java),
            )
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, PlaybackService::class.java))
        }
    }
}

/**
 * The player and its session, shared inside the process between plugin and service.
 *
 * A holder rather than a binder because both sides live in the same process and the plugin
 * needs the `ExoPlayer` itself (surface, per-item headers); see [PlaybackService] for why
 * that is deliberate.
 */
object PlaybackHolder {
    var player: ExoPlayer? = null
    var session: MediaSession? = null
    internal var audio: AudioSessionPlayer? = null
}
