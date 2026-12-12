package media.streamarr.player

import androidx.media3.common.C
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Which entries the long-press track menu offers.
 *
 * The dialog itself cannot be tested here — it needs an Activity and a decoder — but the decision
 * that produced two defects in this session's UI work can be: an entry that appears for a track
 * type the film does not have opens an empty chooser, and a missing entry makes a subtitle track
 * unreachable exactly when it is needed.
 */
class TrackMenuTest {
    @Test
    fun `no tracks means no menu`() {
        assertEquals(emptyList<Int>(), TrackMenu.entries(hasAudio = false, hasText = false))
    }

    @Test
    fun `audio only offers the audio entry`() {
        assertEquals(
            listOf(C.TRACK_TYPE_AUDIO),
            TrackMenu.entries(hasAudio = true, hasText = false),
        )
    }

    @Test
    fun `subtitles only offers the subtitle entry`() {
        assertEquals(
            listOf(C.TRACK_TYPE_TEXT),
            TrackMenu.entries(hasAudio = false, hasText = true),
        )
    }

    @Test
    fun `both are offered, audio first`() {
        // Order matters for muscle memory: the first entry is the one a thumb hits.
        assertEquals(
            listOf(C.TRACK_TYPE_AUDIO, C.TRACK_TYPE_TEXT),
            TrackMenu.entries(hasAudio = true, hasText = true),
        )
    }

    @Test
    fun `subtitles add an explicit off entry`() {
        // Measured on the device: Media3's own chooser showed only "Automatisch" and the track,
        // so "off" has to be its own menu row — otherwise a viewer cannot tell "let the player
        // decide per scene" from "no subtitles at all".
        assertEquals(
            listOf("Ton", "Untertitel", "Untertitel aus"),
            TrackMenu.menuLabels(hasAudio = true, hasText = true),
        )
        assertEquals(listOf("Ton"), TrackMenu.menuLabels(hasAudio = true, hasText = false))
        assertEquals(
            listOf("Untertitel", "Untertitel aus"),
            TrackMenu.menuLabels(hasAudio = false, hasText = true),
        )
        assertEquals(emptyList<String>(), TrackMenu.menuLabels(hasAudio = false, hasText = false))
    }

    @Test
    fun `labels are distinct and cover every entry`() {
        val labels = TrackMenu.entries(true, true).map(TrackMenu::label)
        assertEquals(2, labels.size)
        assertEquals(labels.size, labels.toSet().size)
        assertTrue(labels.all { it.isNotBlank() })
    }
}
