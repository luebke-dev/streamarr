package media.streamarr.player

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.DefaultTimeBar
import androidx.media3.ui.TimeBar
import com.getcapacitor.JSObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

internal data class SpriteCell(val sheet: Int, val column: Int, val row: Int)

internal fun spriteCell(ms: Long, interval: Int, columns: Int, rows: Int): SpriteCell? {
    if (interval <= 0 || columns !in 1..100 || rows !in 1..100) return null
    val frame = (ms.coerceAtLeast(0) / (1000L * interval)).toInt()
    return SpriteCell(frame / (columns * rows), frame % columns, frame / columns % rows)
}

/** A single decoded sheet per player. Seek gestures never block on a network request. */
@androidx.annotation.OptIn(UnstableApi::class)
internal class PlaybackExtras(
    private val view: GesturePlayerView,
    private val action: (String, Int) -> Unit,
) : TimeBar.OnScrubListener {
    private val host = view.host
    private fun dp(value: Int) = (value * view.resources.displayMetrics.density).toInt()
    private val worker = Executors.newSingleThreadExecutor()
    private val timeBar = view.findViewById<DefaultTimeBar>(androidx.media3.ui.R.id.exo_progress)
    private var data = JSObject()
    private var cached: Bitmap? = null
    private var cachedUrl = ""
    private var wanted = ""
    private var position: Long? = null
    private var lastCell: SpriteCell? = null
    private var coverUrl = ""
    private var dismissed = false
    private val preview = panel(LinearLayout.VERTICAL)
    private val frame = ImageView(host)
    private val timestamp = label(14f)
    private val next = panel(LinearLayout.HORIZONTAL)
    private val cover = ImageView(host)
    private val countdown = label(13f)
    private val title = label(15f)
    private fun label(size: Float) = TextView(host).apply {
        textSize = size
        setTextColor(Color.WHITE)
        gravity = Gravity.CENTER
    }
    private fun panel(direction: Int) = LinearLayout(host).apply {
        orientation = direction
        gravity = Gravity.CENTER
        visibility = View.GONE
        setPadding(dp(6), dp(6), dp(6), dp(6))
        background = GradientDrawable().apply {
            setColor(0xF0101722.toInt())
            cornerRadius = dp(12).toFloat()
        }
    }

    init {
        preview.addView(frame, dp(160), dp(90))
        preview.addView(timestamp)
        view.addView(preview, FrameLayout.LayoutParams(dp(172), -2, Gravity.BOTTOM or Gravity.LEFT).apply {
            bottomMargin = dp(96)
        })
        timeBar.addListener(this)
        cover.scaleType = ImageView.ScaleType.CENTER_CROP
        next.addView(cover, dp(90), dp(56))
        next.addView(LinearLayout(host).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), 0, dp(10), 0)
            countdown.setTextColor(0xFF82C4FF.toInt())
            title.maxLines = 1
            title.ellipsize = android.text.TextUtils.TruncateAt.END
            title.maxWidth = dp(200)
            addView(countdown)
            addView(title)
            setOnClickListener { action("next", 0) }
        })
        next.setOnClickListener { action("next", 0) }
        next.addView(Button(host, null, android.R.attr.borderlessButtonStyle).apply {
            text = "×"
            contentDescription = "Automatische Wiedergabe abbrechen"
            textSize = 24f
            setTextColor(Color.WHITE)
            setOnClickListener {
                dismissed = true
                next.visibility = View.GONE
                action("cancel", 0)
            }
        }, dp(48), dp(48))
        view.addView(next, FrameLayout.LayoutParams(-2, -2, Gravity.START or Gravity.BOTTOM).apply {
            marginStart = dp(16)
            bottomMargin = dp(96)
        })
    }

    fun configure(options: JSObject) {
        if (options.optString("itemGuid") != data.optString("itemGuid")) dismissed = false
        data = options
        val navigation = options.optJSONObject("navigation")
        (view.player as? PlaybackNavigation)?.update(navigation)
        // These setters also refresh Media3's enabled state for a visible controller.
        view.setShowPreviousButton(navigation != null)
        view.setShowNextButton(navigation != null)
        wanted = ""
        lastCell = null
        position?.let { render(it) }
        tick()
    }

    fun quality(): Boolean {
        val options = data.optJSONArray("qualities") ?: return false
        if (options.length() < 2) return false
        val labels = Array(options.length()) { options.optString(it) }
        val selected = data.optInt("selected", 0)
        AlertDialog.Builder(host).setTitle("Streamingqualität")
            .setSingleChoiceItems(labels, selected) { dialog, index ->
                dialog.dismiss()
                if (index != selected) action("quality", index)
            }.show()
        return true
    }

    fun tick() {
        val player = view.player ?: return
        val remaining = player.duration - player.currentPosition
        val episode = data.optString("nextTitle")
        if (dismissed || episode.isBlank() || remaining !in 1L..15000L || position != null || view.touchLocked) {
            next.visibility = View.GONE
            return
        }
        next.visibility = View.VISIBLE
        title.text = episode
        countdown.text = "Nächste Folge in ${(remaining + 999) / 1000} s  ›"
        val url = data.optString("nextImage")
        if (coverUrl != url) {
            coverUrl = url
            cover.setImageDrawable(null)
            if (url.isNotBlank()) fetch(url, 1) { if (url == coverUrl) cover.setImageBitmap(it) }
        }
        cover.visibility = if (cover.drawable == null) View.GONE else View.VISIBLE
    }

    private fun fetch(url: String, sample: Int, done: (Bitmap?) -> Unit) {
        if (worker.isShutdown) return
        worker.execute {
            val result = runCatching {
                val connection = URL(url).openConnection() as HttpURLConnection
                try {
                    connection.connectTimeout = 3000
                    connection.readTimeout = 5000
                    connection.instanceFollowRedirects = false
                    if (connection.responseCode != 200) return@runCatching null
                    connection.inputStream.use {
                        BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample })
                    }
                } finally {
                    connection.disconnect()
                }
            }.getOrNull()
            if (!worker.isShutdown) host.runOnUiThread { if (!worker.isShutdown) done(result) }
        }
    }

    private fun render(ms: Long) {
        position = ms
        next.visibility = View.GONE
        preview.visibility = View.VISIBLE
        val elapsed = ms / 1000
        timestamp.text = android.text.format.DateUtils.formatElapsedTime(elapsed)
        val fraction = ms.toFloat() / (view.player?.duration ?: 1L).coerceAtLeast(1L)
        preview.x = (view.width * fraction - dp(86)).coerceIn(0f, (view.width - dp(172)).coerceAtLeast(0).toFloat())
        val manifest = data.optJSONObject("manifest")
        val columns = manifest?.optInt("columns") ?: 0
        val rows = manifest?.optInt("rows") ?: 0
        val cell = spriteCell(ms, manifest?.optInt("interval_seconds") ?: 0, columns, rows)
        if (cell != null && lastCell == cell) return
        frame.visibility = View.GONE
        lastCell = null
        if (cell == null) return
        val url = manifest?.optJSONArray("urls")?.optString(cell.sheet).orEmpty()
        if (url.isBlank()) return
        val sheet = cached
        if (sheet != null && url == cachedUrl) {
            val w = sheet.width / columns
            val h = sheet.height / rows
            if (w < 1 || h < 1) return
            frame.setImageBitmap(Bitmap.createBitmap(sheet, cell.column * w, cell.row * h, w, h))
            frame.visibility = View.VISIBLE
            lastCell = cell
        } else if (wanted != url) {
            wanted = url
            fetch(url, 2) { bitmap ->
                if (wanted != url) return@fetch
                wanted = ""
                if (bitmap == null) return@fetch
                cached = bitmap
                cachedUrl = url
                position?.let { render(it) }
            }
        }
    }

    override fun onScrubStart(bar: TimeBar, ms: Long) = render(ms)
    override fun onScrubMove(bar: TimeBar, ms: Long) = render(ms)
    override fun onScrubStop(bar: TimeBar, ms: Long, canceled: Boolean) {
        position = null
        preview.visibility = View.GONE
        if (cachedUrl != wanted) wanted = ""
    }

    fun release() {
        timeBar.removeListener(this)
        worker.shutdownNow()
        cached = null
    }
}
