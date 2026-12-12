package media.streamarr.player

import android.app.Activity
import android.graphics.Color
import android.view.Gravity
import android.view.MotionEvent
import android.view.SurfaceView
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView

/** The game owns orientation and the WebView. Only touches inside this view belong to Media3. */
@androidx.annotation.OptIn(UnstableApi::class)
internal fun gameVideo(host: Activity, action: (String, Int) -> Unit): PlayerView {
    val root = host.findViewById<FrameLayout>(android.R.id.content)
    val density = host.resources.displayMetrics.density
    val width = root.videoWidth()
    val view = PlayerView(host).apply {
        useController = false
        descendantFocusability = ViewGroup.FOCUS_BLOCK_DESCENDANTS
        isFocusable = false
        setBackgroundColor(Color.BLACK)
        setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING)
    }
    root.addView(view, FrameLayout.LayoutParams(width, width * 9 / 16, Gravity.TOP or Gravity.LEFT))
    (view.videoSurfaceView as? SurfaceView)?.setZOrderMediaOverlay(true)
    view.x = (root.width - width - 18 * density).coerceAtLeast(0f)
    view.y = 48 * density
    view.setOnClickListener { action("controls", 0) }
    var dx = 0f
    var dy = 0f
    var moved = false
    val slop = android.view.ViewConfiguration.get(host).scaledTouchSlop
    view.setOnTouchListener { _, event ->
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                dx = view.x - event.rawX
                dy = view.y - event.rawY
                moved = false
            }
            MotionEvent.ACTION_MOVE -> {
                val x = event.rawX + dx
                val y = event.rawY + dy
                if (moved || kotlin.math.abs(x - view.x) + kotlin.math.abs(y - view.y) > slop) {
                    moved = true
                    view.x = x.coerceIn(0f, (root.width - view.width).coerceAtLeast(0).toFloat())
                    view.y = y.coerceIn(0f, (root.height - view.height).coerceAtLeast(0).toFloat())
                }
            }
            MotionEvent.ACTION_UP -> if (!moved) view.performClick()
        }
        true
    }
    return view
}

private fun FrameLayout.videoWidth() =
    minOf((224 * resources.displayMetrics.density).toInt(), width / 2, height * 2 / 3)

@androidx.annotation.OptIn(UnstableApi::class)
internal fun PlayerView.setGameVideoSize(large: Boolean) {
    val root = parent as? FrameLayout ?: return
    val base = root.videoWidth()
    val size = if (large) minOf(base * 3 / 2, root.width * 2 / 3) else base
    val h = size * 9 / 16
    layoutParams = layoutParams.apply {
        width = size
        height = h
    }
    x = x.coerceAtMost((root.width - size).toFloat())
    y = y.coerceAtMost((root.height - h).toFloat())
}
