package media.streamarr.player

import android.content.Context
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID

/** Only the encrypted GameSessions file holds the read-only capability. */
internal object GamePush {
    fun sameAccount(old: JSONObject?, data: JSONObject): Boolean =
        old != null && old.optString("owner") == data.optString("owner") &&
            old.optString("url") == data.optString("url")

    fun active(data: JSONObject): Boolean = data.optBoolean("push") &&
        data.optString("pushToken").isNotBlank() && data.optString("transport") == PushTransport.name

    private val linkOrigin = Regex("""https://[a-f0-9]{32}\.link\.streamarr\.luebke\.dev""")
    private const val sessionsPath = "/api/coordinator/sessions"

    fun sessionsUrl(data: JSONObject, cellular: Boolean): String {
        val selected = data.getString("url")
        val link = data.optString("linkUrl")
        // The WebView may still be asleep on its last LAN URL when Firebase wakes us.
        return if (cellular && selected.startsWith("https://") && linkOrigin.matches(link))
            link + sessionsPath else selected
    }

    fun sessionsUrl(c: Context, data: JSONObject): String {
        val cellular = runCatching {
            val cm = c.getSystemService(android.net.ConnectivityManager::class.java)
            cm.getNetworkCapabilities(cm.activeNetwork).streamTransport() == "cellular"
        }.getOrDefault(false)
        return sessionsUrl(data, cellular)
    }

    fun url(c: Context, data: JSONObject) = sessionsUrl(c, data) + "/push"

    fun installation(old: JSONObject?, data: JSONObject): String {
        // The login device is already a per-install UUID known by this server.
        val id = data.optString("localDevice")
        if (runCatching { UUID.fromString(id).toString() }.getOrNull() == id) return id
        val previous = if (sameAccount(old, data)) old?.optString("device").orEmpty() else ""
        return previous.ifBlank { UUID.randomUUID().toString() }
    }

    fun registrationDue(data: JSONObject, now: Long = System.currentTimeMillis()): Boolean =
        data.optBoolean("push") && (!active(data) || data.has("retryAt")) &&
            data.optLong("retryAt") <= now

    fun retryLater(data: JSONObject, now: Long = System.currentTimeMillis()) {
        val delay = (data.optLong("retryDelay") * 2).coerceIn(30_000L, 900_000L)
        data.put("retryAt", now + delay).put("retryDelay", delay)
    }

    // Runs on the serial session worker. Never follow a redirect with credentials.
    fun configure(c: Context, old: JSONObject?, next: JSONObject?) {
        val enabled = next?.optBoolean("push") == true
        if (next != null && enabled) next.put("device", installation(old, next))
        val same = next != null && sameAccount(old, next)
        val unchanged = same && old != null && next != null &&
            old.optString("device") == next.optString("device") &&
            old.optBoolean("gamePush", true) == next.optBoolean("gamePush", true) &&
            old.optBoolean("mediaPush") == next.optBoolean("mediaPush")
        // A confirmed route change replaces the same slot. Never copy a capability
        // to the other URL or wait for an unreachable LAN DELETE first.
        val switch = old != null && next != null && old.optString("owner") == next.optString("owner") &&
            old.optString("device") == next.optString("device") &&
            (sessionsUrl(old, true) == next.optString("url") || sessionsUrl(next, true) == old.optString("url"))
        if (old != null && old.optString("pushToken").isNotBlank() &&
            (!enabled || (!unchanged && !switch))) {
            runCatching {
                request(c, old, "DELETE", "Push " + old.getString("pushToken"), null)
            }
        }
        if (next == null || !enabled) return
        val force = next.remove("renew") == true
        next.put("transport", PushTransport.name)
        next.remove("pushToken")
        if (unchanged && old != null) {
            if (active(old)) next.put("pushToken", old.getString("pushToken"))
            if (old.has("retryAt")) {
                next.put("retryAt", old.optLong("retryAt")).put("retryDelay", old.optLong("retryDelay"))
            }
            if (!force && next.optString("token") == old.optString("token") && !registrationDue(next)) return
        }
        val payload = JSONObject().put("device", next.getString("device"))
        payload.put("games", next.optBoolean("gamePush", true))
        payload.put("media", next.optBoolean("mediaPush"))
        runCatching {
            PushTransport.firebaseToken(c)?.let { payload.put("firebase", it) }
            val response = request(c, next, "POST", "Bearer " + next.getString("token"), payload)
            next.put("pushToken", JSONObject(response).getString("token"))
            next.remove("retryAt")
            next.remove("retryDelay")
        }.onFailure {
            retryLater(next)
            android.util.Log.w("GamePush", "Registration unavailable, will retry")
        }
    }

    private fun request(c: Context, data: JSONObject, method: String, auth: String, body: JSONObject?): String {
        val conn = URL(url(c, data)).openConnection() as HttpURLConnection
        try {
            conn.instanceFollowRedirects = false
            conn.connectTimeout = 5000
            conn.readTimeout = 6000
            conn.requestMethod = method
            conn.setRequestProperty("Authorization", auth)
            if (body != null) {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            check(conn.responseCode in 200..299)
            return conn.inputStream.bufferedReader().use { it.readText() }
        } finally { conn.disconnect() }
    }
}
