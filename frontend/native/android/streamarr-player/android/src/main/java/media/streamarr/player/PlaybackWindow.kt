package media.streamarr.player

import android.app.Activity
import android.content.pm.ActivityInfo
import android.os.Build
import android.view.WindowManager
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat

/** Temporary immersive settings shared by video and game playback. */
internal class PlaybackWindow(private val activity: Activity) {
    private val window = activity.window
    private val controller = WindowCompat.getInsetsController(window, window.decorView)
    private val previousBehavior = controller.systemBarsBehavior
    private val previousOrientation = activity.requestedOrientation
    private val keepAwake = WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
    private val alreadyAwake = window.attributes.flags and keepAwake != 0
    private val bars = WindowInsetsCompat.Type.systemBars()
    private val previousInsets = ViewCompat.getRootWindowInsets(window.decorView)

    fun enter() {
        if (Build.VERSION.SDK_INT < 24 || !activity.isInMultiWindowMode) {
            activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_USER_LANDSCAPE
        }
        window.addFlags(keepAwake)
        controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        controller.hide(bars)
    }

    fun exit() {
        if (!alreadyAwake) window.clearFlags(keepAwake)
        controller.systemBarsBehavior = previousBehavior
        for (type in listOf(WindowInsetsCompat.Type.statusBars(), WindowInsetsCompat.Type.navigationBars())) {
            if (previousInsets?.isVisible(type) != false) controller.show(type)
        }
        activity.requestedOrientation = previousOrientation
    }
}
