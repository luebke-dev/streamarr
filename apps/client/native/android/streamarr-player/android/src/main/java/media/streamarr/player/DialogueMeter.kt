package media.streamarr.player

import androidx.media3.common.C
import androidx.media3.exoplayer.audio.TeeAudioProcessor
import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Heuristic for centred, voice-band sound. Never records samples or reads a microphone. */
internal class DialogueMeter : TeeAudioProcessor.AudioBufferSink {
    @Volatile var enabled = false
    @Volatile private var until = 0L
    fun active() = enabled && System.nanoTime() < until
    private var channels = 0
    private var window = 0
    private var low = 0.0
    private var high = 0.0
    private var bass = 0.0
    private var treble = 0.0
    private var midEnergy = 0.0
    private var sideEnergy = 0.0
    private var total = 0.0
    private var count = 0
    private var hits = 0

    override fun flush(sampleRateHz: Int, channelCount: Int, encoding: Int) {
        channels = if (encoding == C.ENCODING_PCM_16BIT && sampleRateHz >= 8000) channelCount else 0
        if (channels == 0) return
        window = sampleRateHz / 40
        low = 1 - kotlin.math.exp(-2 * Math.PI * 150 / sampleRateHz)
        high = 1 - kotlin.math.exp(-2 * Math.PI * 3600 / sampleRateHz)
        bass = 0.0
        treble = 0.0
        until = 0
        hits = 0
        clearWindow()
    }

    private fun clearWindow() {
        count = 0
        midEnergy = 0.0
        sideEnergy = 0.0
        total = 0.0
    }

    override fun handleBuffer(buffer: ByteBuffer) {
        if (!enabled || channels <= 0) return
        val pcm = buffer.duplicate().order(ByteOrder.nativeOrder())
        val step = channels * 2
        var i = pcm.position()
        while (i + step <= pcm.limit()) {
            val left = pcm.getShort(i).toDouble()
            val right = if (channels > 1) pcm.getShort(i+2).toDouble() else left
            val centre = if (channels >= 3) pcm.getShort(i+4).toDouble() else (left + right) / 2
            val side = (left - right) / 2
            bass += low * (centre - bass)
            treble += high * (centre - treble)
            val band = treble - bass
            midEnergy += band * band
            sideEnergy += side * side
            total += centre * centre
            if (++count == window) {
                val voice = total > window * 220.0 * 220.0 && midEnergy > total * .52 && total > sideEnergy * 2
                hits = if (voice) hits + 1 else 0
                if (hits >= 3) until = System.nanoTime() + 700_000_000L
                clearWindow()
            }
            i += step
        }
    }
}
