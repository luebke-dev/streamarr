package media.streamarr.player

import android.app.Activity
import androidx.appcompat.app.AlertDialog
import androidx.media3.common.C
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.TrackSelectionDialogBuilder

/**
 * Track choice during playback, from a long press on the picture.
 *
 * The app's own audio/subtitle menu cannot be used here: it lives in the WebView, and the
 * player surface is drawn *above* the WebView, so the menu is unreachable exactly while a
 * film runs. Media3 ships the dialog for this (`TrackSelectionDialogBuilder`), and it changes
 * `trackSelectionParameters` on the running player — no server round trip, no reload.
 *
 * Long press rather than a button: the controller layout belongs to Media3, and replacing it
 * to add one icon would fork a layout that changes between versions. A long press on the
 * picture is one line and cannot fall out of sync with an upstream layout.
 *
 * # "Off" versus "automatic"
 *
 * Subtitles get the disabled entry (`setIsDisabled`), so a viewer can turn them off; leaving
 * them on "automatic" keeps Media3's own choice for each scene. The two are distinct states in
 * `Player.trackSelectionParameters`, which is what `setTrack("subtitle", "off")` sets from the
 * web interface.
 */
@UnstableApi
object TrackMenu {
    private const val AUDIO = "Ton"
    private const val SUBTITLE = "Untertitel"
    private const val SUBTITLE_OFF = "Untertitel aus"

    /**
     * Which chooser entries to offer, in order.
     *
     * Pure on purpose: the interesting part of this menu is the decision, not the dialog, and a
     * decision can be tested without a decoder, an activity or a device.
     */
    fun entries(hasAudio: Boolean, hasText: Boolean): List<Int> = buildList {
        if (hasAudio) add(C.TRACK_TYPE_AUDIO)
        if (hasText) add(C.TRACK_TYPE_TEXT)
    }

    /** The menu label for a track type. */
    fun label(type: Int): String = if (type == C.TRACK_TYPE_AUDIO) AUDIO else SUBTITLE

    /**
     * The menu's labels, in order.
     *
     * "Untertitel aus" is its own entry and not a row inside the chooser: `setIsDisabled(true)`
     * on Media3's builder did **not** produce a "none" row on the device (measured — the chooser
     * showed only "Automatisch" and the track), and the difference between *off* and
     * *automatic* is the one thing a viewer actually needs: automatic hands the choice back to
     * the player at the next scene, off stays off.
     */
    fun menuLabels(hasAudio: Boolean, hasText: Boolean): List<String> = buildList {
        if (hasAudio) add(AUDIO)
        if (hasText) add(SUBTITLE)
        if (hasText) add(SUBTITLE_OFF)
    }

    /** Turns subtitles off instead of letting the player choose. */
    fun disableSubtitles(player: Player) {
        player.trackSelectionParameters = player.trackSelectionParameters
            .buildUpon()
            .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true)
            .build()
    }

    /** Shows the chooser for [player]; no-op when there is nothing to choose between. */
    fun show(activity: Activity, player: Player) {
        val hasAudio = player.currentTracks.groups.any { it.type == C.TRACK_TYPE_AUDIO }
        val hasText = player.currentTracks.groups.any { it.type == C.TRACK_TYPE_TEXT }
        val labels = menuLabels(hasAudio, hasText)
        if (labels.isEmpty()) return

        AlertDialog.Builder(activity)
            .setItems(labels.toTypedArray()) { _, which ->
                val chosen = labels[which]
                if (chosen == SUBTITLE_OFF) {
                    disableSubtitles(player)
                    return@setItems
                }

                val type = if (chosen == AUDIO) C.TRACK_TYPE_AUDIO else C.TRACK_TYPE_TEXT
                TrackSelectionDialogBuilder(
                    activity,
                    chosen,
                    player,
                    type,
                )
                    // Subtitle tracks can be switched off; audio cannot (silence is not a
                    // meaningful choice for a film).
                    .setIsDisabled(type == C.TRACK_TYPE_TEXT)
                    .build()
                    .show()
            }
            .show()
    }
}
