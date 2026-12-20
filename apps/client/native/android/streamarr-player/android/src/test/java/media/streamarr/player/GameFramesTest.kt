package media.streamarr.player

import org.junit.Assert.*
import org.junit.Test

class GameFramesTest {
    @Test fun measureGapAcrossPollsAndClearItBetweenGames() {
        val frames = GameFrames()
        frames.drawn(10_000_000L)
        frames.sample()
        frames.drawn(527_500_000L)
        assertEquals(517.5, frames.lastIntervalMs()!!, .001)
        frames.drawn(535_500_000L)
        assertEquals(8.0, frames.lastIntervalMs()!!, .001)
        frames.reset()
        assertNull(frames.lastIntervalMs())
    }

    @Test fun distinguishQueuedAndDroppedFramesAndResetOnHandoff() {
        val frames = GameFrames()
        repeat(24) { frames.submit() }
        repeat(20) { frames.drawn(1L + it * 8_000_000L) }
        assertEquals(GameFrames.Sample(20, 2, 8.0), frames.sample())
        assertNull(frames.sample().p95)
        frames.reset()
        frames.submit()
        frames.drawn(900_000_000L)
        assertEquals(GameFrames.Sample(1, 0, null), frames.sample())
    }
}
