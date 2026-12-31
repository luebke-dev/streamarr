package media.streamarr.player

import android.app.Activity
import android.graphics.Color
import android.provider.Settings
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.PlayerView
import kotlin.math.roundToInt

/** Media3 owns decoding and subtitles. The shared player above it owns all input. */
@androidx.annotation.OptIn(UnstableApi::class)
class PlayerSurface(
    private val activity: Activity,
    private val web: WebView,
    private val onVideoControls: (Boolean) -> Unit,
) {
    private var playerView: PlayerView? = null
    private var mini: PlayerView? = null
    private var bounds: org.json.JSONObject? = null
    private var pipContent = PipContent.NONE
    private var immersive: PlaybackWindow? = null
    private var previousBrightness = -1f

    val fullscreen get() = immersive?.fullscreen == true
    val zoomed get() = playerView?.resizeMode == AspectRatioFrameLayout.RESIZE_MODE_ZOOM

    fun toggleFullscreen(): Boolean {
        immersive?.toggleFullscreen()
        return fullscreen
    }

    fun zoom(fill: Boolean) {
        playerView?.resizeMode = if (fill) AspectRatioFrameLayout.RESIZE_MODE_ZOOM else AspectRatioFrameLayout.RESIZE_MODE_FIT
    }

    // Only change this window. A negative value restores Android's automatic brightness.
    var brightness: Int
        get() {
            val value = activity.window.attributes.screenBrightness.takeIf { it >= 0f }
                ?: (Settings.System.getInt(activity.contentResolver, Settings.System.SCREEN_BRIGHTNESS, 128) / 255f)
            return (value.coerceIn(0f, 1f) * 200).roundToInt() - 100
        }
        set(value) {
            if (playerView == null) return
            activity.window.attributes = activity.window.attributes.apply {
                screenBrightness = ((value + 100) / 200f).coerceIn(0.03f, 1f)
            }
        }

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

    internal fun configure(options: com.getcapacitor.JSObject) {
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

    fun attach(request: PlaybackRequest): PlayerView {
        (if (request.gameOverlay) mini else playerView)?.let { return it }
        detach()
        val view = videoBehindControls(web, request.gameOverlay)
        if (request.gameOverlay) {
            mini = view
            systemPip(pipContent)
        } else {
            playerView = view
            previousBrightness = activity.window.attributes.screenBrightness
            immersive = PlaybackWindow(activity).also { it.enter() }
            onVideoControls(true)
        }
        return view
    }

    fun detach() {
        val view = playerView ?: mini ?: return
        view.player = null
        (view.parent as? ViewGroup)?.removeView(view)
        mini = null
        bounds = null
        // A companion shares the game's window and WebView background.
        if (playerView == null) return
        playerView = null
        onVideoControls(false)
        immersive?.exit()
        immersive = null
        activity.window.attributes = activity.window.attributes.apply { screenBrightness = previousBrightness }
        web.setBackgroundColor(Color.BLACK)
    }
}
