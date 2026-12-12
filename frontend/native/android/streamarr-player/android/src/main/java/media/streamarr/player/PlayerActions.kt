package media.streamarr.player

import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import androidx.appcompat.app.AlertDialog
import androidx.media3.common.C
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.AspectRatioFrameLayout
import androidx.media3.ui.PlayerView
import androidx.media3.ui.TrackSelectionDialogBuilder

/** Extend the Media3 controller without replacing its timeline or transport controls. */
@androidx.annotation.OptIn(UnstableApi::class)
internal fun GesturePlayerView.installActions(transcoding: () -> Boolean) {
    val density = resources.displayMetrics.density
    val bar = LinearLayout(host).apply {
        setBackgroundColor(0xCC101722.toInt())
    }
    val strip = HorizontalScrollView(host).apply {
        addView(bar)
        visibility = View.GONE
    }
    addView(strip, FrameLayout.LayoutParams(-2, -2, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
        topMargin = (8 * density).toInt()
    })
    setControllerVisibilityListener(PlayerView.ControllerVisibilityListener { visibility ->
        strip.visibility = if (touchLocked) View.GONE else visibility
    })

    fun button(label: String, action: () -> Unit) = Button(host, null, android.R.attr.borderlessButtonStyle).apply {
        text = label
        isAllCaps = false
        setTextColor(Color.WHITE)
        minHeight = (48 * density).toInt()
        setOnClickListener { action() }
    }

    bar.addView(button("Ton & Untertitel") { player?.let { TrackMenu.show(host, it) } })
    bar.addView(button("Bildformat") {
        val modes = listOf(AspectRatioFrameLayout.RESIZE_MODE_FIT, AspectRatioFrameLayout.RESIZE_MODE_ZOOM)
        AlertDialog.Builder(host).setTitle("Bildformat")
            .setSingleChoiceItems(arrayOf("Einpassen", "Bildschirm füllen (beschneiden)"), modes.indexOf(resizeMode)) { dialog, index ->
                resizeMode = modes[index]
                dialog.dismiss()
            }.show()
    })
    bar.addView(button("Qualität") {
        val current = player ?: return@button
        val videos = current.currentTracks.groups.filter { it.type == C.TRACK_TYPE_VIDEO }
        if (videos.sumOf { it.length } > 1) {
            TrackSelectionDialogBuilder(host, "Qualität", current, C.TRACK_TYPE_VIDEO).build().show()
        } else {
            AlertDialog.Builder(host).setTitle("Qualität")
                .setMessage("Dieser Stream bietet nur eine Qualitätsstufe.\n\n" + streamDetails(current, transcoding()))
                .setPositiveButton(android.R.string.ok, null).show()
        }
    })
    bar.addView(button("Info") {
        player?.let {
            AlertDialog.Builder(host).setTitle("Wiedergabeinformationen")
                .setMessage(streamDetails(it, transcoding())).setPositiveButton(android.R.string.ok, null).show()
        }
    })

    val shield = FrameLayout(host).apply { visibility = View.GONE }
    val unlock = button("Entsperren") {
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
    bar.addView(button("Sperren") {
        touchLocked = true
        hideController()
        useController = false
        strip.visibility = View.GONE
        shield.visibility = View.VISIBLE
        reveal()
    })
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
