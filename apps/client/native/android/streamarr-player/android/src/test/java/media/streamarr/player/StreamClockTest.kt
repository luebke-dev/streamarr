package media.streamarr.player

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class StreamClockTest {
    private val clock = StreamClock(offset = 183000L, duration = 3304120L)

    @Test
    fun `seek inside generated segments uses local time`() {
        assertEquals(0L, clock.localTarget(183000L, 40000L))
        assertEquals(39999L, clock.localTarget(222999L, 40000L))
    }

    @Test
    fun `both directions outside generated segments need a new stream`() {
        assertNull(clock.localTarget(0L, 40000L))
        assertNull(clock.localTarget(223000L, 40000L))
        assertNull(clock.localTarget(2000000L, 40000L))
    }
}
