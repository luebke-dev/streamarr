package media.streamarr.player

import android.graphics.Color
import android.view.SurfaceView
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView
import kotlin.math.roundToInt

internal const val GAME_VIDEO_TAG = "streamarr.game.video"

// The game renderer, this Media3 surface and the transparent controller WebView
// share one parent. The WebView owns hit testing, including dragging the video.
@androidx.annotation.OptIn(UnstableApi::class)
internal fun gameVideo(web: WebView): PlayerView {
    val parent = web.parent as ViewGroup
    val view = PlayerView(web.context).apply {
        tag = GAME_VIDEO_TAG
        useController = false
        descendantFocusability = ViewGroup.FOCUS_BLOCK_DESCENDANTS
        isFocusable = false
        setBackgroundColor(Color.BLACK)
        setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING)
        (videoSurfaceView as? SurfaceView)?.setZOrderMediaOverlay(true)
    }
    web.setBackgroundColor(Color.TRANSPARENT)
    parent.addView(view, parent.indexOfChild(web), ViewGroup.LayoutParams(1, 1))
    return view
}

internal fun View.placeGameVideo(web: WebView, bounds: org.json.JSONObject) {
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
