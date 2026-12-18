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

    fun url(data: JSONObject) = data.getString("url") + "/push"

    // Runs on the serial session worker. Never follow a redirect with credentials.
    fun configure(c: Context, old: JSONObject?, next: JSONObject?) {
        val same = next != null && sameAccount(old, next)
        val unchanged = same && old != null && next != null &&
            old.optBoolean("gamePush", true) == next.optBoolean("gamePush", true) &&
            old.optBoolean("mediaPush") == next.optBoolean("mediaPush")
        if (old != null && old.optString("pushToken").isNotBlank() &&
            (!unchanged || next?.optBoolean("push") != true)) {
            runCatching {
                request(old, "DELETE", "Push " + old.getString("pushToken"), null)
            }
        }
        if (next == null || !next.optBoolean("push")) return
        val device = if (same) old?.optString("device").orEmpty() else ""
        next.put("device", device.ifBlank { UUID.randomUUID().toString() })
        next.put("transport", PushTransport.name)
        if (unchanged && old != null && active(old)) {
            next.put("pushToken", old.getString("pushToken"))
            if (next.optString("token") == old.optString("token") && !next.optBoolean("renew")) return
        }
        val payload = JSONObject().put("device", next.getString("device"))
        payload.put("games", next.optBoolean("gamePush", true))
        payload.put("media", next.optBoolean("mediaPush"))
        PushTransport.firebaseToken(c)?.let { payload.put("firebase", it) }
        val response = request(next, "POST", "Bearer " + next.getString("token"), payload)
        next.put("pushToken", JSONObject(response).getString("token"))
    }

    private fun request(data: JSONObject, method: String, auth: String, body: JSONObject?): String {
        val conn = URL(url(data)).openConnection() as HttpURLConnection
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
