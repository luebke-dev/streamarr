package media.streamarr.player

import android.app.Activity
import android.app.PictureInPictureParams
import android.content.pm.PackageManager
import android.os.Build
import android.util.Rational
import android.util.Log

/**
 * Picture-in-Picture, entered from the activity's `onUserLeaveHint`.
 *
 * That callback is the only reliable moment: `enterPictureInPictureMode` refuses to run once
 * the activity is already in the background, so a listener on "app went to background" (the
 * web layer's `appStateChange`) is always one step too late. `MainActivity` gets a three-line
 * override for it — see `Containerfile.android`, which patches the generated activity.
 *
 * The aspect ratio comes from the decoded video, not from the phone: a 4:3 film in a 20:9
 * window would otherwise sit in a PiP box with black bars on both sides.
 */
object PipSupport {
    private const val TAG = "StreamarrPip"

    fun enterIfPlaying(activity: Activity) {
        val player = PlaybackHolder.player ?: return
        if (!player.isPlaying) return
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = activity.packageManager
        if (!manager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {
            Log.i(TAG, "Gerät ohne PiP: Wiedergabe läuft im Hintergrund weiter.")
            return
        }

        val size = player.videoSize
        val params = PictureInPictureParams.Builder().apply {
            if (size.height > 0 && size.width.toDouble() / size.height in 0.42..2.38) {
                setAspectRatio(Rational(size.width, size.height))
            }
        }.build()

        val entered = try {
            activity.enterPictureInPictureMode(params)
        } catch (_: IllegalStateException) {
            false
        }
        Log.i(TAG, if (entered) "PiP betreten" else "PiP abgelehnt (Activity nicht im Vordergrund?)")
    }
}
