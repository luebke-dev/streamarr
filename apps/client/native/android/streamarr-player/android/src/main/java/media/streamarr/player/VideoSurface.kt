package media.streamarr.player

import android.graphics.Color
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView
import kotlin.math.roundToInt

internal const val GAME_VIDEO_TAG = "streamarr.game.video"

// Keep the controller WebView on top of both Media3 surfaces. Regular playback
// uses a SurfaceView. The movable companion needs a TextureView for blending.
@androidx.annotation.OptIn(UnstableApi::class)
internal fun videoBehindControls(web: WebView, gameOverlay: Boolean): PlayerView {
    val parent = web.parent as ViewGroup
    val view = if (gameOverlay) {
        val layout = LayoutInflater.from(web.context)
        (layout.inflate(R.layout.streamarr_game_video, parent, false) as PlayerView).apply {
            tag = GAME_VIDEO_TAG
        }
    } else PlayerView(web.context)
    view.apply {
        useController = false
        descendantFocusability = ViewGroup.FOCUS_BLOCK_DESCENDANTS
        isFocusable = false
        setBackgroundColor(Color.BLACK)
        setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING)
    }
    web.setBackgroundColor(Color.TRANSPARENT)
    val size = if (gameOverlay) 1 else ViewGroup.LayoutParams.MATCH_PARENT
    parent.addView(view, parent.indexOfChild(web), ViewGroup.LayoutParams(size, size))
    return view
}

internal fun View.placeGameVideo(web: WebView, bounds: org.json.JSONObject) {
    alpha = bounds.optDouble("opacity", 1.0).takeIf { it.isFinite() }?.coerceIn(0.1, 1.0)?.toFloat() ?: 1f
    val w = web.width
    val h = web.height
    if (w == 0 || h == 0) return
    fun fraction(key: String) = bounds.optDouble(key, 0.0).takeIf { it.isFinite() }?.coerceIn(0.0, 1.0) ?: 0.0
    val videoWidth = (w * fraction("width")).roundToInt().coerceAtLeast(1)
    val videoHeight = (h * fraction("height")).roundToInt().coerceAtLeast(1)
    if (layoutParams.width != videoWidth || layoutParams.height != videoHeight) {
        layoutParams = layoutParams.apply {
            width = videoWidth
            height = videoHeight
        }
    }
    x = web.x + (w * fraction("x")).roundToInt().coerceAtMost(w - videoWidth)
    y = web.y + (h * fraction("y")).roundToInt().coerceAtMost(h - videoHeight)
}
