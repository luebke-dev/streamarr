package media.streamarr.player

import java.util.UUID
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class GamePushTest {
    private val url = "https://example.org/api/coordinator/sessions"
    private val remote = "https://" + "a".repeat(32) + ".link.streamarr.luebke.dev"
    private val localId = UUID.randomUUID().toString()

    private fun data() = JSONObject().put("url", url).put("owner", "one")
        .put("localDevice", localId).put("push", true).put("linkUrl", remote)

    @Test fun installationSurvivesRouteSwitchWithoutSharingTheCapability() {
        val local = data()
        val link = data().put("url", GamePush.sessionsUrl(local, true))
        assertEquals(localId, GamePush.installation(null, local))
        assertEquals(localId, GamePush.installation(local, link))
        assertFalse(GamePush.sameAccount(local, link))
        assertFalse(GamePush.sameAccount(local, data().put("owner", "another")))
        val legacy = data().put("localDevice", "legacy")
        val id = GamePush.installation(null, legacy)
        assertEquals(id, GamePush.installation(legacy.put("device", id), legacy))
    }

    @Test fun onlyConfirmedHttpsLinkCanReplaceTheSleepingLanRoute() {
        assertEquals(url, GamePush.sessionsUrl(data(), false))
        assertEquals("$remote/api/coordinator/sessions", GamePush.sessionsUrl(data(), true))
        for (invalid in listOf("", "$remote.attacker.example", "$remote/", "$remote@invalid.example",
                               remote.replace("https:", "http:"), "$remote?redirect=1")) {
            assertEquals(url, GamePush.sessionsUrl(data().put("linkUrl", invalid), true))
        }
        val insecure = url.replace("https:", "http:")
        assertEquals(insecure, GamePush.sessionsUrl(data().put("url", insecure), true))
    }

    @Test fun failedEnrollmentRetriesWithoutAnotherLoginAndBacksOff() {
        val pending = data()
        assertTrue(GamePush.registrationDue(pending, 0))
        GamePush.retryLater(pending, 0)
        assertFalse(GamePush.registrationDue(pending, 29_999))
        assertTrue(GamePush.registrationDue(pending, 30_000))
        GamePush.retryLater(pending, 30_000)
        assertFalse(GamePush.registrationDue(pending, 89_999))
        assertTrue(GamePush.registrationDue(pending, 90_000))
        repeat(10) { GamePush.retryLater(pending, 100_000) }
        assertEquals(1_000_000L, pending.getLong("retryAt"))
        assertFalse(GamePush.registrationDue(pending.put("push", false), 1_000_000L))
        assertFalse(GamePush.registrationDue(data().put("pushToken", "test").put("transport", PushTransport.name)))
    }
}
