package media.streamarr.player

import android.app.Activity
import android.app.PictureInPictureParams
import android.content.pm.PackageManager
import android.os.Build
import android.util.Rational
import android.util.Log

internal enum class PipContent { VIDEO, GAME, NONE }

internal fun pipContent(videoPlaying: Boolean, gameReady: Boolean) = when {
    videoPlaying -> PipContent.VIDEO
    gameReady -> PipContent.GAME
    else -> PipContent.NONE
}

/** Enter synchronously from onUserLeaveHint, before the activity goes into the background. */
object PipSupport {
    fun available(activity: Activity) =
        Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            activity.packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)

    fun enter(activity: Activity, width: Int, height: Int): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || activity.isFinishing ||
            activity.isInPictureInPictureMode || !available(activity)
        ) return false

        val params = PictureInPictureParams.Builder().apply {
            if (width > 0 && height > 0) {
                val ratio = (width.toDouble() / height).coerceIn(0.42, 2.38)
                setAspectRatio(Rational((ratio * 10000).toInt(), 10000))
            }
        }.build()
        return try {
            activity.enterPictureInPictureMode(params)
        } catch (error: RuntimeException) {
            Log.i("StreamarrPip", "PiP unavailable", error)
            false
        }
    }
}
