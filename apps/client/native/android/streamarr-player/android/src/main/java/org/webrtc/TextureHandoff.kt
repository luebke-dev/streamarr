package org.webrtc

import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit

/**
 * AndroidVideoDecoder has one pending texture slot. If a second output is
 * dequeued too soon it discards that output. Give the texture callback up to
 * half a frame to clear the slot. Never wait on the input or renderer thread.
 */
internal class TextureHandoff(fps: Int) {
    private val timeoutNs = minOf(4_000_000L, 500_000_000L / fps)
    private val consumed = Semaphore(0)
    // Only the codec output thread accesses pending.
    private var pending = false

    fun submitting() {
        consumed.drainPermits()
        pending = true
    }

    fun onTexture() {
        consumed.release()
    }

    fun awaitPrevious(): Boolean {
        if (!pending) return true
        try {
            if (consumed.tryAcquire(timeoutNs, TimeUnit.NANOSECONDS)) pending = false
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
        // On timeout WebRTC decides whether the next frame can be displayed.
        return !pending
    }
}
