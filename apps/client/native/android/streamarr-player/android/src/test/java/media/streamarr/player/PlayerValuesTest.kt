package media.streamarr.player

import org.junit.Assert.*
import org.junit.Test

class PlayerValuesTest {
    @Test fun labelOmitsUnknownMedia3Values() {
        assertEquals("1920 × 1080 · 4000 kbit/s", videoTrackLabel(1920, 1080, 4000000))
        assertEquals("1280 × 720", videoTrackLabel(1280, 720, -1))
        assertEquals("900 kbit/s", videoTrackLabel(-1, -1, 900000))
        assertNull(videoTrackLabel(-1, -1, -1))
    }

    @Test fun mediaStepsUseTheCurrentOutputRange() {
        assertEquals(0, volumeStep(-1.0, 15))
        assertEquals(8, volumeStep(50.0, 15))
        assertEquals(15, volumeStep(101.0, 15))
        assertEquals(5, volumeStep(50.0, 10))
    }
}
