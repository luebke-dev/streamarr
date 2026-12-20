package org.webrtc

import org.junit.Assert.*
import org.junit.Test

class TextureHandoffTest {
    @Test fun onlyWaitForSubmittedFrames() {
        val handoff = TextureHandoff(120)
        assertTrue(handoff.awaitPrevious())
        handoff.submitting()
        handoff.onTexture()
        assertTrue(handoff.awaitPrevious())
        assertTrue(handoff.awaitPrevious())
    }

    @Test(timeout = 1000) fun timeoutDoesNotLoseTheOutstandingTexture() {
        val handoff = TextureHandoff(120)
        handoff.submitting()
        assertFalse(handoff.awaitPrevious())
        handoff.onTexture()
        assertTrue(handoff.awaitPrevious())
    }

    @Test(timeout = 1000) fun staleSignalCannotReleaseTheNextTexture() {
        val handoff = TextureHandoff(120)
        handoff.onTexture()
        handoff.submitting()
        assertFalse(handoff.awaitPrevious())
    }
}
