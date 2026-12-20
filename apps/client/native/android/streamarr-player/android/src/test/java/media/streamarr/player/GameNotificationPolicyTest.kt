package media.streamarr.player

import org.junit.Assert.*
import org.junit.Test

class GameNotificationPolicyTest {
    @Test fun onlyHideTheLocalSoloSession() {
        assertFalse(GameNotificationPolicy.showOngoing(true, 1))
        assertTrue(GameNotificationPolicy.showOngoing(true, 2))
        assertTrue(GameNotificationPolicy.showOngoing(false, 1))
        assertTrue(GameNotificationPolicy.showOngoing(false, 0))
    }

    @Test fun inactivityFollowsAdminThreshold() {
        assertEquals(false, GameNotificationPolicy.idle(1799, 30))
        assertEquals(true, GameNotificationPolicy.idle(1800, 30))
        assertEquals(true, GameNotificationPolicy.idle(60, 1))
        assertEquals(false, GameNotificationPolicy.idle(86400, 0))
        assertNull(GameNotificationPolicy.idle(-1, 30))
    }
}
