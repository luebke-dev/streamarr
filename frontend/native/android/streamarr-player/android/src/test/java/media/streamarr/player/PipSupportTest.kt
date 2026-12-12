package media.streamarr.player

import org.junit.Assert.assertEquals
import org.junit.Test

class PipSupportTest {
    @Test fun playingVideoTakesPriorityOverTheGame() {
        assertEquals(PipContent.VIDEO, pipContent(videoPlaying = true, gameReady = true))
        assertEquals(PipContent.VIDEO, pipContent(videoPlaying = true, gameReady = false))
    }

    @Test fun gameOnlyRequiresAnAvailableFrame() {
        assertEquals(PipContent.GAME, pipContent(videoPlaying = false, gameReady = true))
        assertEquals(PipContent.NONE, pipContent(videoPlaying = false, gameReady = false))
    }
}
