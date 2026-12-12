package media.streamarr.player

import androidx.media3.common.C
import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class DialogueMeterTest {
    @Test fun ignoresSilenceAndBassAndLeavesTheAudioBufferIntact() {
        val meter = DialogueMeter()
        meter.flush(48000, 2, C.ENCODING_PCM_16BIT)
        fun play(hz: Int) {
            val b = ByteBuffer.allocate(4800*4).order(ByteOrder.nativeOrder())
            repeat(4800) { i ->
                val sample = (5000 * kotlin.math.sin(2 * Math.PI * i * hz / 48000)).toInt().toShort()
                b.putShort(sample).putShort(sample)
            }
            b.flip()
            meter.handleBuffer(b)
            assertEquals(0, b.position())
        }
        play(800)
        assertFalse(meter.active())
        meter.enabled = true
        play(0)
        play(50)
        assertFalse(meter.active())
        play(800)
        assertTrue(meter.active())
        meter.enabled = false
        assertFalse(meter.active())
    }
}
