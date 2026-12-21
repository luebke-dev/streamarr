package media.streamarr.player

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextClock
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.widget.TooltipCompat
import androidx.media3.common.C
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.DefaultTimeBar
import androidx.media3.ui.PlayerView
import androidx.media3.ui.R as Media3R
import androidx.media3.ui.TrackSelectionDialogBuilder

/** Extend the Media3 controller without replacing its timeline or transport controls. */
@androidx.annotation.OptIn(UnstableApi::class)
internal fun GesturePlayerView.installActions(onParty: () -> Unit, onTransfer: () -> Unit, transcoding: () -> Boolean) {
    val density = resources.displayMetrics.density
    fun dp(value: Int) = (value * density).toInt()
    // A soft edge behind the controls leaves the middle of the picture visible.
    findViewById<View>(Media3R.id.exo_controls_background).background = GradientDrawable(
        GradientDrawable.Orientation.TOP_BOTTOM,
        intArrayOf(0xCC030910.toInt(), 0x24000000, 0x47000000, 0xEC030910.toInt()),
    )
    findViewById<View>(Media3R.id.exo_bottom_bar).apply {
        setBackgroundColor(Color.TRANSPARENT)
        setPadding(dp(12), 0, dp(12), 0)
    }
    findViewById<DefaultTimeBar>(Media3R.id.exo_progress).apply {
        setPlayedColor(0xFF2997FF.toInt())
        setScrubberColor(Color.WHITE)
        setBufferedColor(0x99FFFFFF.toInt())
        setUnplayedColor(0x42FFFFFF)
        setPadding(dp(16), 0, dp(16), 0)
    }
    findViewById<TextView>(Media3R.id.exo_position).textSize = 15f
    findViewById<TextView>(Media3R.id.exo_duration).apply {
        textSize = 15f
        setTextColor(0xC0FFFFFF.toInt())
    }
    findViewById<ImageButton>(Media3R.id.exo_play_pause).apply {
        layoutParams = LinearLayout.LayoutParams(dp(72), dp(72)).apply {
            val gap = dp(if (resources.configuration.screenWidthDp < 360) 12 else 28)
            setMargins(gap, 0, gap, 0)
        }
        setPadding(dp(4), dp(4), dp(4), dp(4))
        scaleType = ImageView.ScaleType.FIT_CENTER
    }

    // Keep Settings and the overflow toggle in Media3's expected order. Each action
    // participates in the controller's layout, hide animation and narrow-screen overflow.
    val bar = findViewById<LinearLayout>(Media3R.id.exo_basic_controls)
    val settings = bar.findViewById<View>(Media3R.id.exo_settings)
    val size = dp(48)
    fun button(label: String, icon: Int, action: () -> Unit) {
        val control = ImageButton(host, null, android.R.attr.borderlessButtonStyle).apply {
            contentDescription = label
            TooltipCompat.setTooltipText(this, label)
            setImageResource(icon)
            scaleType = ImageView.ScaleType.CENTER
            setPadding(0, 0, 0, 0)
            setOnClickListener { action() }
        }
        bar.addView(control, bar.indexOfChild(settings), LinearLayout.LayoutParams(size, size))
    }

    button("Wiedergabe übertragen", R.drawable.sa_devices, onTransfer)
    button("Gruppensitzung", R.drawable.sa_party, onParty)
    button("Ton & Untertitel", R.drawable.sa_tracks) { player?.let { TrackMenu.show(host, it) } }
    button("Bildformat", R.drawable.sa_aspect) {
        val modes = listOf(AspectRatioFrameLayout.RESIZE_MODE_FIT, AspectRatioFrameLayout.RESIZE_MODE_ZOOM)
        AlertDialog.Builder(host).setTitle("Bildformat")
            .setSingleChoiceItems(arrayOf("Einpassen", "Bildschirm füllen (beschneiden)"), modes.indexOf(resizeMode)) { dialog, index ->
                resizeMode = modes[index]
                dialog.dismiss()
            }.show()
    }
    button("Qualität", R.drawable.sa_quality) {
        val current = player ?: return@button
        val videos = current.currentTracks.groups.filter { it.type == C.TRACK_TYPE_VIDEO }
        if (videos.sumOf { it.length } > 1) {
            TrackSelectionDialogBuilder(host, "Qualität", current, C.TRACK_TYPE_VIDEO).build().show()
        } else if (!extras.quality()) {
            AlertDialog.Builder(host).setTitle("Qualität")
                .setMessage("Dieser Stream bietet nur eine Qualitätsstufe.\n\n" + streamDetails(current, transcoding()))
                .setPositiveButton(android.R.string.ok, null).show()
        }
    }
    button("Info", R.drawable.sa_info) {
        player?.let {
            AlertDialog.Builder(host).setTitle("Wiedergabeinformationen")
                .setMessage(streamDetails(it, transcoding())).setPositiveButton(android.R.string.ok, null).show()
        }
    }

    val shield = FrameLayout(host).apply { visibility = View.GONE }
    val unlock = Button(host).apply {
        text = "Entsperren"
        isAllCaps = false
        setTextColor(Color.WHITE)
        background = GradientDrawable().apply {
            setColor(0xEE101722.toInt())
            cornerRadius = dp(24).toFloat()
        }
        setPadding(dp(24), 0, dp(24), 0)
    }
    unlock.setOnClickListener {
        shield.visibility = View.GONE
        touchLocked = false
        useController = true
        showController()
    }
    val hide = Runnable { unlock.visibility = View.GONE }
    fun reveal() {
        unlock.visibility = View.VISIBLE
        unlock.removeCallbacks(hide)
        unlock.postDelayed(hide, 3000)
    }
    shield.addView(unlock, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
    shield.setOnClickListener { reveal() }
    addView(shield, FrameLayout.LayoutParams(-1, -1))
    button("Sperren", R.drawable.sa_lock) {
        touchLocked = true
        hideController()
        useController = false
        shield.visibility = View.VISIBLE
        reveal()
    }
}

private fun streamDetails(player: Player, transcoding: Boolean): String = buildList {
    add(if (transcoding) "Server-Transcoding" else "Direkte Wiedergabe")
    val size = player.videoSize
    if (size.width > 0) add("${size.width} × ${size.height}")
    for (group in player.currentTracks.groups) {
        if (group.type != C.TRACK_TYPE_VIDEO && group.type != C.TRACK_TYPE_AUDIO) continue
        for (i in 0 until group.length) {
            if (!group.isTrackSelected(i)) continue
            val format = group.getTrackFormat(i)
            val fields = listOfNotNull(
                format.codecs ?: format.sampleMimeType,
                format.bitrate.takeIf { it > 0 }?.let { "${it / 1000} kbit/s" },
                format.frameRate.takeIf { it > 0 }?.let { "$it fps" },
                format.channelCount.takeIf { it > 0 }?.let { "$it Kanäle" },
            )
            if (fields.isNotEmpty()) add(fields.joinToString(" · "))
        }
    }
}.joinToString("\n")

@androidx.annotation.OptIn(UnstableApi::class)
internal fun GesturePlayerView.installHeading(back: () -> Unit) {
    fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
    val row = LinearLayout(host).apply {
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(12), 0, dp(24), 0)
        visibility = View.GONE
    }
    row.addView(ImageButton(host, null, android.R.attr.borderlessButtonStyle).apply {
        contentDescription = "Zurück"
        setImageResource(R.drawable.sa_back)
        scaleType = ImageView.ScaleType.CENTER
        setOnClickListener { back() }
    }, dp(48), dp(48))
    fun line(size: Float, color: Int) = TextView(host).apply {
        textSize = size
        setTextColor(color)
        maxLines = 1
        ellipsize = TextUtils.TruncateAt.END
    }
    heading = line(18f, Color.WHITE).apply { setTypeface(typeface, Typeface.BOLD) }
    episode = line(14f, 0xE0FFFFFF.toInt())
    row.addView(LinearLayout(host).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(8), 0, 0, 0)
        addView(heading)
        addView(episode)
    }, LinearLayout.LayoutParams(0, -2, 1f))
    // TextClock follows the device locale, time zone and 12/24-hour preference.
    row.addView(TextClock(host).apply {
        textSize = 17f
        setTextColor(Color.WHITE)
        setTypeface(typeface, Typeface.BOLD)
        setPadding(dp(16), 0, 0, 0)
        setSingleLine()
    }, LinearLayout.LayoutParams(-2, -2))
    addView(row, FrameLayout.LayoutParams(-1, dp(64), Gravity.TOP))
    setControllerVisibilityListener(PlayerView.ControllerVisibilityListener { visible ->
        row.visibility = if (touchLocked) View.GONE else visible
    })
}

internal fun GesturePlayerView.setHeading(request: PlaybackRequest) {
    // The view can be reused for a different title before its metadata arrives.
    setShowPreviousButton(false)
    setShowNextButton(false)
    heading.text = request.title ?: request.episodeTitle ?: "Streamarr"
    episode.text = request.episodeTitle
    episode.visibility = if (episode.text.isNullOrBlank() || episode.text == heading.text) View.GONE else View.VISIBLE
}
