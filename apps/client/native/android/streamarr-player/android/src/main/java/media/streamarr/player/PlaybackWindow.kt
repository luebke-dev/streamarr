package media.streamarr.player

import android.app.Activity
import android.content.pm.ActivityInfo
import android.os.Build
import android.view.ViewGroup
import android.view.WindowManager
import com.getcapacitor.Bridge
import com.getcapacitor.CapacitorWebView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat

/** Temporary immersive settings shared by video and game playback. */
internal class PlaybackWindow(private val activity: Activity, private val gameBridge: Bridge? = null) {
    private val controls = gameBridge?.webView as? CapacitorWebView
    private val window = activity.window
    private val controller = WindowCompat.getInsetsController(window, window.decorView)
    private val previousBehavior = controller.systemBarsBehavior
    private val previousStream = activity.volumeControlStream
    private val previousOrientation = activity.requestedOrientation
    private val keepAwake = WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
    private val alreadyAwake = window.attributes.flags and keepAwake != 0
    private val bars = WindowInsetsCompat.Type.systemBars()
    private val previousInsets = ViewCompat.getRootWindowInsets(window.decorView)

    private val previousCutout = if (Build.VERSION.SDK_INT >= 28) window.attributes.layoutInDisplayCutoutMode else 0

    var fullscreen = false
        private set

    fun toggleFullscreen() {
        fullscreen = !fullscreen
        if (fullscreen) controller.hide(bars) else controller.show(bars)
    }

    fun enter() {
        fullscreen = true
        // Capacitor normally reserves the camera strip for the entire WebView.
        // Match the native game surface even after rotation or transient bars.
        controls?.let { web ->
            if (Build.VERSION.SDK_INT >= 28) {
                window.attributes = window.attributes.apply {
                    layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
                }
            }
            ViewCompat.setOnApplyWindowInsetsListener(web) { view, _ ->
                val params = view.layoutParams as ViewGroup.MarginLayoutParams
                if (params.leftMargin != 0 || params.rightMargin != 0 ||
                    params.topMargin != 0 || params.bottomMargin != 0) {
                    params.setMargins(0, 0, 0, 0)
                    view.layoutParams = params
                }
                WindowInsetsCompat.CONSUMED
            }
            ViewCompat.requestApplyInsets(web)
        }
        activity.volumeControlStream = android.media.AudioManager.STREAM_MUSIC
        if (Build.VERSION.SDK_INT < 24 || !activity.isInMultiWindowMode) {
            activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_USER_LANDSCAPE
        }
        window.addFlags(keepAwake)
        controller.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        controller.hide(bars)
    }

    fun exit() {
        fullscreen = false
        controls?.let { web ->
            ViewCompat.setOnApplyWindowInsetsListener(web, null)
            web.edgeToEdgeHandler(requireNotNull(gameBridge))
            if (Build.VERSION.SDK_INT >= 28) {
                window.attributes = window.attributes.apply { layoutInDisplayCutoutMode = previousCutout }
            }
            ViewCompat.requestApplyInsets(web)
        }
        activity.volumeControlStream = previousStream
        if (!alreadyAwake) window.clearFlags(keepAwake)
        controller.systemBarsBehavior = previousBehavior
        for (type in listOf(WindowInsetsCompat.Type.statusBars(), WindowInsetsCompat.Type.navigationBars())) {
            if (previousInsets?.isVisible(type) != false) controller.show(type) else controller.hide(type)
        }
        activity.requestedOrientation = previousOrientation
    }
}
