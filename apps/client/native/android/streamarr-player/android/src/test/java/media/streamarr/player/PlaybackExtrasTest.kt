package media.streamarr.player

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PlaybackExtrasTest {
    @Test fun absoluteTimeSelectsSheetAndCell() {
        assertEquals(SpriteCell(0, 9, 9), spriteCell(999999, 10, 10, 10))
        assertEquals(SpriteCell(1, 0, 0), spriteCell(1000000, 10, 10, 10))
        assertEquals(SpriteCell(1, 2, 1), spriteCell(1120000, 10, 10, 10))
    }

    @Test fun invalidManifestHasNoFrame() {
        assertNull(spriteCell(200, 0, 10, 10))
        assertNull(spriteCell(200, 10, 0, 10))
    }
}
