package media.streamarr.player

internal object GameNotificationPolicy {
    fun showOngoing(local: Boolean, devices: Int) = !local || devices > 1

    // A missing measurement must not rearm a dismissed alert.
    fun idle(seconds: Long, minutes: Int): Boolean? = when {
        minutes <= 0 -> false
        seconds < 0 -> null
        else -> seconds >= minutes * 60L
    }
}
