package media.streamarr.player

import android.app.Activity
import android.graphics.Color
import android.view.SurfaceView
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.PlayerView

/**
 * The native video surface, laid over the WebView.
 *
 * This is the Android shape of the decision in ADR 001 ("the webview is UI chrome") — and
 * it runs into the Android version of the same problem the desktop hit on Wayland: a
 * WebView draws into its own surface, and a video surface placed above it covers the
 * interface regardless of what the HTML says. There is no airspace hole-punching on
 * Android without putting the whole interface into a native view hierarchy.
 *
 * So the model is the same as the desktop's *Weg A*: while a video plays, the surface sits
 * above the WebView and the interface is hidden; when it stops, the surface is removed and
 * the interface is back. The HTML page keeps ownership of *what* plays and *where* the
 * playback is, the surface owns the pixels.
 *
 * It is a `PlayerView`, not a bare `SurfaceView`, and that is a correction made on the
 * device: a bare surface shows the film and nothing else. No pause, no seek, no way back
 * except the system gesture — measured on the Pixel, and the interface underneath is
 * unreachable by definition, because the surface is drawn over it. `PlayerView` puts the
 * controller (play/pause, timeline, times) on the same layer as the picture, where a tap
 * can reach it.
 *
 * `setZOrderMediaOverlay(true)` on the inner surface is what makes it sit above the
 * WebView's surface without also floating over dialogs and the status bar the way
 * `setZOrderOnTop` would.
 */
// `TrackSelectionDialogBuilder` (used through TrackMenu) is Media3's unstable API.
@androidx.annotation.OptIn(UnstableApi::class)
class PlayerSurface(private val activity: Activity) {
    private var playerView: PlayerView? = null

    /**
     * Adds the view to the activity's content view and returns it, so the caller can attach
     * its player.
     *
     * Idempotent: a second `load` while something is playing reuses the view instead of
     * stacking a new one on top of the old — the leak that would show as a black frame.
     */
    fun attach(): PlayerView {
        playerView?.let { return it }

        val created = GesturePlayerView(activity).apply {
            // The controller: shown on tap, hidden again after a few seconds so it does not
            // sit over the picture. `useController` is the whole point of PlayerView here.
            useController = true
            keepScreenOn = true
            controllerShowTimeoutMs = 4000
            setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING)
            // Letterbox instead of stretching: a 4:3 film on a 20:9 phone must not be
            // distorted, and the black bars are what a viewer expects.
            resizeMode = AspectRatioFrameLayout.RESIZE_MODE_FIT
            setBackgroundColor(Color.BLACK)
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
        }
        val root = activity.findViewById<ViewGroup>(android.R.id.content)
        root.addView(created)
        // Must be set after the view exists; it applies to the surface PlayerView inflated.
        (created.videoSurfaceView as? SurfaceView)?.setZOrderMediaOverlay(true)
        created.onLongPress = {
            created.player?.let { TrackMenu.show(activity, it) }
        }
        applySystemBarInsets(created)
        playerView = created
        return created
    }

    /**
     * Keeps the controller out of the system bars.
     *
     * Capacitor's `adjustMarginsForEdgeToEdge: force` insets the **WebView**, not this view —
     * it is added to the activity's content root on top of everything. Measured on the
     * Pixel: the timeline and the time labels sat exactly on the navigation buttons, so the
     * seek bar was half behind the system bar and the gear icon landed next to it.
     */
    private fun applySystemBarInsets(view: PlayerView) {
        ViewCompat.setOnApplyWindowInsetsListener(view) { target, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            val params = target.layoutParams as FrameLayout.LayoutParams
            params.setMargins(bars.left, bars.top, bars.right, bars.bottom)
            target.layoutParams = params
            // Not consumed: the bars' insets are still true for everything else.
            insets
        }
        ViewCompat.requestApplyInsets(view)
    }

    /** Removes the view again, so the interface is visible and no view is leaked. */
    fun detach() {
        val view = playerView ?: return
        playerView = null
        // Drop the player first: a detached view that still holds one keeps the decoder
        // alive and the audio playing with nothing on screen.
        view.player = null
        val parent = view.parent as? ViewGroup
        parent?.removeView(view)
    }
}

/**
 * A `PlayerView` that reports a long press.
 *
 * `setOnLongClickListener` is not enough: `PlayerView` handles touches itself to toggle the
 * controller, so the listener on the view never sees the press. Detecting the gesture in
 * `dispatchTouchEvent` sees every event before any child can consume it, and still passes the
 * event on, so the controller behaves exactly as before.
 */
private class GesturePlayerView(context: android.content.Context) : PlayerView(context) {
    var onLongPress: (() -> Unit)? = null

    private val detector = android.view.GestureDetector(
        context,
        object : android.view.GestureDetector.SimpleOnGestureListener() {
            override fun onDoubleTap(event: android.view.MotionEvent): Boolean {
                val current = player ?: return false
                if (!current.isCurrentMediaItemSeekable || event.y > height * .75f) return false
                val delta = when {
                    event.x < width * .4f -> -10_000L
                    event.x > width * .6f -> 10_000L
                    else -> return false
                }
                val limit = current.duration.takeIf { it > 0 } ?: Long.MAX_VALUE
                current.seekTo((current.currentPosition + delta).coerceIn(0L, limit))
                showController()
                return true
            }

            override fun onLongPress(event: android.view.MotionEvent) {
                onLongPress?.invoke()
            }
        },
    )

    override fun dispatchTouchEvent(event: android.view.MotionEvent): Boolean {
        detector.onTouchEvent(event)
        return super.dispatchTouchEvent(event)
    }
}
