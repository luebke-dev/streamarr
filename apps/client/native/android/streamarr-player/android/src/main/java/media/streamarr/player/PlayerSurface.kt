package media.streamarr.player

import android.app.Activity
import android.media.AudioManager
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.widget.Button
import android.widget.TextView
import kotlin.math.abs
import kotlin.math.roundToInt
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
class PlayerSurface(private val activity: Activity, private val web: android.webkit.WebView) {
    private var playerView: GesturePlayerView? = null
    private var mini: PlayerView? = null
    private var bounds: org.json.JSONObject? = null
    private var pipContent = PipContent.NONE

    internal fun systemPip(content: PipContent) {
        pipContent = content
        val video = mini ?: return
        video.visibility = if (content == PipContent.GAME) View.INVISIBLE else View.VISIBLE
        if (content == PipContent.VIDEO) {
            video.alpha = 1f
            video.translationX = 0f
            video.translationY = 0f
            video.layoutParams = video.layoutParams.apply {
                width = ViewGroup.LayoutParams.MATCH_PARENT
                height = ViewGroup.LayoutParams.MATCH_PARENT
            }
        } else if (content == PipContent.NONE) {
            bounds?.let { video.placeGameVideo(web, it) }
        }
    }

    private var immersive: PlaybackWindow? = null
    private var brightness = -1f
    private var transcoding = false
    internal fun tick() = playerView?.extras?.tick()
    internal fun configure(options: com.getcapacitor.JSObject) {
        playerView?.extras?.configure(options)
        mini?.let { video ->
            if (pipContent == PipContent.NONE) options.optJSONObject("bounds")?.let {
                bounds = it
                video.placeGameVideo(web, it)
            }
            if (options.has("videoVolume")) {
                video.player?.volume = options.optDouble("videoVolume", 1.0).coerceIn(0.0, 1.0).toFloat()
            }
            if (options.has("muted")) video.player?.volume = if (options.optBoolean("muted")) 0f else 1f
        }
    }
    private var skip: Button? = null
    fun skipAction(label: String, onClick: () -> Unit) {
        skip?.apply {
            text = label
            visibility = if (label.isBlank()) View.GONE else View.VISIBLE
            setOnClickListener { onClick() }
        }
    }

    private var partyOpen = false

    /** Keep Media3 attached. Only the transparent WebView with the party sheet moves forward. */
    fun showPartyDialog(open: Boolean) {
        val view = playerView ?: return
        if (partyOpen == open) return
        val root = activity.findViewById<ViewGroup>(android.R.id.content)
        var layer: View = web
        while (layer.parent !== root) layer = layer.parent as? View ?: return
        partyOpen = open
        if (open) {
            view.hideController()
            view.useController = false
            web.setBackgroundColor(Color.TRANSPARENT)
            layer.bringToFront()
        } else {
            view.bringToFront()
            web.setBackgroundColor(Color.BLACK)
            view.useController = true
        }
    }

    /**
     * Adds the view to the activity's content view and returns it, so the caller can attach
     * its player.
     *
     * Idempotent: a second `load` while something is playing reuses the view instead of
     * stacking a new one on top of the old — the leak that would show as a black frame.
     */
    fun attach(request: PlaybackRequest, action: (String, Int) -> Unit): PlayerView {
        if (request.gameOverlay) mini?.let { return it }
        if (mini != null || request.gameOverlay) detach()
        if (request.gameOverlay) {
            return gameVideo(web).also {
                mini = it
                systemPip(pipContent)
            }
        }
        transcoding = request.isTranscode
        playerView?.let {
            it.setHeading(request)
            return it
        }

        brightness = activity.window.attributes.screenBrightness
        immersive = PlaybackWindow(activity).also { it.enter() }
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
        val density = activity.resources.displayMetrics.density
        skip = Button(activity).apply {
            visibility = View.GONE
            isAllCaps = false
            setTextColor(0xFF101722.toInt())
            setPadding((20 * density).toInt(), 0, (20 * density).toInt(), 0)
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(0xF5FFFFFF.toInt())
                cornerRadius = 24 * density
            }
            created.addView(this, FrameLayout.LayoutParams(-2, -2, Gravity.END or Gravity.BOTTOM).apply {
                marginEnd = (24 * density).toInt()
                bottomMargin = (90 * density).toInt()
            })
        }
        created.extras = PlaybackExtras(created, action)
        created.installActions({ action("player:party", 0) }, { action("handoff", 0) }) { this.transcoding }
        created.installHeading { action("player:back", 0) }
        created.setHeading(request)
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
        mini?.let { it.player = null; (it.parent as? ViewGroup)?.removeView(it) }
        mini = null
        bounds = null
        val view = playerView ?: return
        showPartyDialog(false)
        view.extras.release()
        playerView = null
        skip = null
        immersive?.exit()
        immersive = null
        activity.window.attributes = activity.window.attributes.apply { screenBrightness = brightness }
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
@androidx.annotation.OptIn(UnstableApi::class)
internal class GesturePlayerView(internal val host: Activity) : PlayerView(host) {
    lateinit var extras: PlaybackExtras
    lateinit var heading: TextView
    lateinit var episode: TextView
    var touchLocked = false
    private val audio = host.getSystemService(AudioManager::class.java)
    private val feedback = TextView(host).apply {
        setTextColor(Color.WHITE)
        setBackgroundColor(0xBB101722.toInt())
        textSize = 20f
        setPadding(32, 18, 32, 18)
        visibility = View.GONE
    }
    private val hideFeedback = Runnable { feedback.visibility = View.GONE }
    private var ignoreGestures = false
    private var sliding = false
    private var initial = 0f

    init {
        addView(feedback, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
    }

    private fun slide(start: MotionEvent, event: MotionEvent): Boolean {
        val dy = start.y - event.y
        if (!sliding) {
            if (start.y > height * .72f || start.y < height * .08f ||
                start.x in width * .35f..width * .65f ||
                abs(dy) < maxOf(abs(start.x - event.x), 18 * resources.displayMetrics.density)) return false
            sliding = true
            initial = if (start.x < width / 2) {
                host.window.attributes.screenBrightness.takeIf { it >= 0 } ?:
                    (Settings.System.getInt(host.contentResolver, Settings.System.SCREEN_BRIGHTNESS, 128) / 255f)
            } else {
                audio.getStreamVolume(AudioManager.STREAM_MUSIC).toFloat() /
                    audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC).coerceAtLeast(1)
            }
        }
        val light = start.x < width / 2
        val level = (initial + dy / (height * .65f)).coerceIn(if (light) .03f else 0f, 1f)
        if (light) {
            host.window.attributes = host.window.attributes.apply { screenBrightness = level }
        } else if (!audio.isVolumeFixed) {
            val max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
            audio.setStreamVolume(AudioManager.STREAM_MUSIC, (max * level).roundToInt(), 0)
        }
        feedback.text = (if (light) "☀ " else "♫ ") + (level * 100).roundToInt() + "%"
        feedback.visibility = View.VISIBLE
        feedback.removeCallbacks(hideFeedback)
        feedback.postDelayed(hideFeedback, 800)
        return true
    }

    var onLongPress: (() -> Unit)? = null

    private val detector = android.view.GestureDetector(
        context,
        object : android.view.GestureDetector.SimpleOnGestureListener() {
            override fun onScroll(start: MotionEvent?, event: MotionEvent, dx: Float, dy: Float): Boolean =
                start != null && slide(start, event)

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
        // The lock overlay owns touches while playback continues underneath.
        if (touchLocked) return super.dispatchTouchEvent(event)
        if (event.actionMasked == MotionEvent.ACTION_DOWN) {
            sliding = false
            val controls = findViewById<View>(androidx.media3.ui.R.id.exo_bottom_bar)
            val dp = resources.displayMetrics.density
            ignoreGestures = isControllerFullyVisible &&
                (event.y < 64 * dp || event.y >= height - controls.height - 24 * dp)
        }
        if (ignoreGestures) return super.dispatchTouchEvent(event)
        val wasSliding = sliding
        detector.onTouchEvent(event)
        if (sliding) {
            if (!wasSliding) {
                val cancel = MotionEvent.obtain(event)
                cancel.action = MotionEvent.ACTION_CANCEL
                super.dispatchTouchEvent(cancel)
                cancel.recycle()
            }
            return true
        }
        return super.dispatchTouchEvent(event)
    }
}
