package media.streamarr.player

import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.source.ForwardingTimeline

/** Absolute media time for the controller, local segment time for ExoPlayer. */
internal data class StreamClock(val offset: Long, val duration: Long) {
    fun localTarget(target: Long, available: Long): Long? {
        val local = target - offset
        return local.takeIf { it >= 0 && it < available }
    }
}

@androidx.annotation.OptIn(UnstableApi::class)
internal class StreamTimeline(
    private val source: Player,
    private val clock: StreamClock,
    private val restart: (Long) -> Unit,
) : ForwardingPlayer(source) {
    override fun getCurrentTimeline(): Timeline =
        object : ForwardingTimeline(source.currentTimeline) {
            override fun getWindow(index: Int, window: Timeline.Window, projectionUs: Long): Timeline.Window {
                return super.getWindow(index, window, projectionUs).apply {
                    durationUs = clock.duration * 1000
                    isSeekable = true
                    isDynamic = false
                    liveConfiguration = null
                }
            }
        }

    override fun getDuration() = clock.duration
    override fun getContentDuration() = clock.duration
    override fun getCurrentPosition() = clock.offset + source.currentPosition
    override fun getContentPosition() = clock.offset + source.contentPosition
    override fun getBufferedPosition() = clock.offset + source.bufferedPosition
    override fun getContentBufferedPosition() = clock.offset + source.contentBufferedPosition
    override fun seekBack() = seekTo(currentPosition - 10000)
    override fun seekForward() = seekTo(currentPosition + 10000)
    override fun seekTo(mediaItemIndex: Int, positionMs: Long) = seekTo(positionMs)
    override fun seekTo(positionMs: Long) {
        val target = (if (positionMs == C.TIME_UNSET) 0L else positionMs).coerceIn(0, clock.duration - 1)
        val local = clock.localTarget(target, source.duration)
        if (local != null) source.seekTo(local) else restart(target)
    }
}
