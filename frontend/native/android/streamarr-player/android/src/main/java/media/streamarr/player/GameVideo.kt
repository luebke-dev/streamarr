package media.streamarr.player

import android.app.Activity
import android.graphics.Color
import android.view.Gravity
import android.view.MotionEvent
import android.view.SurfaceView
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView

/** The game owns orientation and the WebView. Only touches inside this view belong to Media3. */
@androidx.annotation.OptIn(UnstableApi::class)
internal fun gameVideo(host: Activity, close: () -> Unit): PlayerView {
    val root = host.findViewById<FrameLayout>(android.R.id.content)
    val density = host.resources.displayMetrics.density
    val width = minOf((224 * density).toInt(), root.width / 2, root.height * 2 / 3)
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
    val actions = LinearLayout(host).apply {
        gravity = Gravity.CENTER
        setBackgroundColor(0x95000000.toInt())
    }
    fun button(icon: Int, title: String, click: (ImageButton) -> Unit): ImageButton {
        val size = (44 * density).toInt().coerceAtMost(width / 4)
        val button = ImageButton(host).apply {
            isFocusable = false
            contentDescription = title
            setImageResource(icon)
            setColorFilter(Color.WHITE)
            setBackgroundColor(Color.TRANSPARENT)
            setOnClickListener { click(this) }
        }
        actions.addView(button, size, size)
        return button
    }
    val play = button(android.R.drawable.ic_media_pause, "Play / Pause") { icon ->
        view.player?.run {
            if (playWhenReady) pause() else play()
            icon.setImageResource(if (playWhenReady) android.R.drawable.ic_media_pause else android.R.drawable.ic_media_play)
        }
    }
    button(android.R.drawable.ic_lock_silent_mode_off, "Audio") { icon ->
        view.player?.run {
            volume = if (volume > 0) 0f else 1f
            icon.setImageResource(if (volume > 0) android.R.drawable.ic_lock_silent_mode_off else android.R.drawable.ic_lock_silent_mode)
        }
    }
    button(android.R.drawable.ic_menu_crop, "Size") {
        val size = if (view.width == width) minOf(width * 3 / 2, root.width * 2 / 3) else width
        val height = size * 9 / 16
        view.layoutParams = view.layoutParams.apply {
            this.width = size
            this.height = height
        }
        view.x = minOf(view.x, (root.width - size).toFloat())
        view.y = minOf(view.y, (root.height - height).toFloat())
    }
    button(android.R.drawable.ic_menu_close_clear_cancel, "Close") { close() }
    view.addView(actions, FrameLayout.LayoutParams(-1, -2, Gravity.CENTER))
    val hide = Runnable { actions.visibility = View.GONE }
    fun toggle() {
        play.setImageResource(if (view.player?.playWhenReady == true) android.R.drawable.ic_media_pause else android.R.drawable.ic_media_play)
        view.removeCallbacks(hide)
        actions.visibility = if (actions.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        view.postDelayed(hide, 3200)
    }
    view.postDelayed(hide, 3200)
    view.setOnClickListener { toggle() }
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
