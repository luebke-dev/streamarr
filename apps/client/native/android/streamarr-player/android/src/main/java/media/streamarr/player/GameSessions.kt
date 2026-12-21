package media.streamarr.player

import android.app.*
import android.app.job.*
import android.content.*
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.getcapacitor.JSObject
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.KeyStore
import java.util.UUID
import java.util.concurrent.Executors
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Serialises account changes, push registration and session snapshots. */
internal object GameSessions {
    private const val channel = "game_sessions"
    private const val job = 7245
    private const val idleChannel = "game_inactivity"
    private const val idleId = 7246
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var generation = 0
    private var local = ""
    private val posted = mutableMapOf<String, Pair<String, Long>>()
    var onUnauthorized: ((String) -> Unit)? = null
    private var polling: Runnable? = null

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return store.getKey(channel, null) as? SecretKey ?: KeyGenerator.getInstance("AES", "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(channel, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes("GCM").setEncryptionPaddings("NoPadding").build())
            generateKey()
        }
    }

    private fun file(c: Context) = File(c.noBackupFilesDir, channel)
    private fun read(c: Context): JSONObject {
        val bytes = file(c).readBytes()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes, 0, 12))
        return JSONObject(String(cipher.doFinal(bytes, 12, bytes.size - 12)))
    }

    private fun save(c: Context, data: JSONObject) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val target = file(c)
        val temp = File(target.parentFile, "$channel.new")
        temp.writeBytes(cipher.iv + cipher.doFinal(data.toString().toByteArray()))
        check(temp.renameTo(target))
    }

    // Use the existing encrypted account and serial worker even when the WebView sleeps.
    fun remote(c: Context, owner: String, device: String, command: String, seconds: Long?) {
        val version = generation
        worker.execute {
            runCatching {
                val data = read(c)
                if (version != generation || owner != data.optString("owner")) return@execute
                val base = GamePush.sessionsUrl(c, data).removeSuffix("/lightrays/sessions")
                val url = URL(base + "/devices/by-id/" + android.net.Uri.encode(device) + "/commands")
                val conn = url.openConnection() as HttpURLConnection
                try {
                    conn.instanceFollowRedirects = false
                    conn.connectTimeout = 4000
                    conn.readTimeout = 5000
                    conn.requestMethod = "POST"
                    conn.doOutput = true
                    conn.setRequestProperty("Content-Type", "application/json")
                    conn.setRequestProperty("Authorization", "Bearer " + data.getString("token"))
                    val payload = JSONObject().put("position", seconds)
                    val body = JSONObject().put("command", command).put("payload", payload)
                    conn.outputStream.use { it.write(body.toString().toByteArray()) }
                    if (conn.responseCode == 401) main.post { onUnauthorized?.invoke(owner) }
                } finally {
                    conn.disconnect()
                }
            }.onFailure { android.util.Log.w("RemoteMedia", "Remote command unavailable") }
        }
    }

    fun readPush(c: Context, callback: (JSONObject?) -> Unit) {
        val version = generation
        worker.execute {
            val data = runCatching { read(c) }.getOrNull()?.takeIf(GamePush::active)
            main.post { callback(data.takeIf { version == generation }) }
        }
    }

    private fun renew(c: Context, old: JSONObject): JSONObject {
        val next = JSONObject(old.toString()).put("renew", true)
        GamePush.configure(c, old, next)
        save(c, next)
        return next
    }

    fun renewPush(c: Context) {
        worker.execute {
            val old = runCatching { read(c) }.getOrNull() ?: return@execute
            if (!old.optBoolean("push")) return@execute
            runCatching { renew(c, old) }
        }
    }

    // Main thread. Invalidate in-flight responses before changing accounts.
    fun configure(c: Context, data: JSObject) {
        generation++
        polling?.let { main.removeCallbacks(it) }
        val scheduler = c.getSystemService(JobScheduler::class.java)
        val owner = data.optString("owner")
        local = data.optString("local")
        val enabled = owner.isNotBlank() && data.optString("token").isNotBlank()
        val games = enabled && data.optBoolean("games", true)
        val media = enabled && data.optBoolean("mediaPush")
        if (!enabled || (RemoteMedia.subscribed && !media && !RemoteMedia.foreground)) RemoteMedia.clear(c)
        RemoteMedia.subscribed = media
        // Preserve the alert history across process restarts for the same account.
        if (!games || c.getSharedPreferences(channel, Context.MODE_PRIVATE).all.values.any {
                !(it as? String).orEmpty().startsWith("$owner/")
            }) render(c, "", JSONArray())
        val version = generation
        val next = if (enabled) JSONObject(data.toString()) else null
        if (next?.optBoolean("push") != true) PushTransport.stop(c)
        worker.execute {
            val old = runCatching { read(c) }.getOrNull()
            if (next == null || !GamePush.sameAccount(old, next)) {
                file(c).delete()
                runCatching { InboxNotifications.clear(c) }
            }
            runCatching { GamePush.configure(c, old, next) }
            val ready = next != null && runCatching { save(c, next) }.isSuccess && GamePush.active(next)
            main.post {
                if (version == generation) {
                    if (ready) PushTransport.start(c) else PushTransport.stop(c)
                }
            }
        }
        if (!games && !media) {
            scheduler.cancel(job)
            return
        }
        if (scheduler.allPendingJobs.none { it.id == job }) {
            scheduler.schedule(JobInfo.Builder(job, ComponentName(c, GameSessionJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPeriodic(900_000L).build())
        }
        polling = object : Runnable {
            override fun run() {
                refresh(c) {
                    if (polling === this) {
                        val interval = when {
                            !PushTransport.connected -> if (posted.isEmpty()) 20000L else 15000L
                            posted.isEmpty() -> 900000L
                            else -> 60000L
                        }
                        main.postDelayed(this, interval)
                    }
                }
            }
        }.also { it.run() }
    }

    fun refresh(c: Context, done: () -> Unit) {
        val version = generation
        worker.execute {
            var expiredOwner: String? = null
            var card: JSONObject? = null
            val pictures = mutableMapOf<String, Bitmap>()
            val result = runCatching {
                val saved = read(c)
                val data = if (version == generation && GamePush.registrationDue(saved)) {
                    renew(c, saved).also { registration ->
                        if (GamePush.active(registration)) main.post {
                            if (version == generation) PushTransport.start(c)
                        }
                    }
                } else saved
                val active = GamePush.active(data)
                val endpoint = GamePush.sessionsUrl(c, data)
                val localDevice = data.optString("localDevice")
                if (active && data.optBoolean("mediaPush") && localDevice.isNotBlank()) {
                    runCatching {
                        val media = URL(endpoint + "/push/media?local_device=" + android.net.Uri.encode(localDevice)).openConnection() as HttpURLConnection
                        try {
                            media.instanceFollowRedirects = false
                            media.connectTimeout = 4000
                            media.readTimeout = 5000
                            media.setRequestProperty("Authorization", "Push " + data.getString("pushToken"))
                            when (media.responseCode) {
                                200 -> {
                                    val snapshot = JSONObject(media.inputStream.bufferedReader().use { it.readText() })
                                    val sessions = snapshot.optJSONArray("sessions") ?: JSONArray()
                                    if ((0 until sessions.length()).all { index ->
                                            val row = sessions.getJSONObject(index)
                                            row.optString("owner") == data.getString("owner") &&
                                                row.optString("device") != localDevice
                                        }) card = snapshot
                                }
                                401 -> {
                                    data.remove("pushToken")
                                    save(c, data)
                                    expiredOwner = data.getString("owner")
                                }
                                403 -> card = JSONObject()
                            }
                        } finally { media.disconnect() }
                    }
                }
                if (!data.optBoolean("games", true) || expiredOwner != null) return@runCatching null
                val push = active && data.optBoolean("gamePush", true)
                val url = if (push) "$endpoint/push" else "$endpoint?previews=true"
                val conn = URL(url).openConnection() as HttpURLConnection
                try {
                    conn.connectTimeout = 5000
                    conn.readTimeout = 6000
                    conn.instanceFollowRedirects = false
                    conn.setRequestProperty("Authorization", if (push) "Push " + data.getString("pushToken")
                        else "Bearer " + data.getString("token"))
                    val rows = when (conn.responseCode) {
                        200 -> JSONArray(conn.inputStream.bufferedReader().use { it.readText() })
                        401 -> {
                            if (push) {
                                data.remove("pushToken")
                                save(c, data)
                            }
                            expiredOwner = data.getString("owner")
                            null
                        }
                        403 -> JSONArray()
                        else -> null
                    }
                    // Decode on the worker. A malformed or unavailable preview must
                    // never hide the session controls or block the game thread.
                    rows?.let {
                        for (i in 0 until it.length()) {
                            val row = it.optJSONObject(i) ?: continue
                            val encoded = row.remove("preview") as? String ?: continue
                            val bitmap = decodePreview(encoded) ?: continue
                            pictures[row.getString("session_id")] = bitmap
                            row.put("pictureHash", encoded.hashCode())
                        }
                        data.getString("owner") to it
                    }
                } finally { conn.disconnect() }
            }.getOrNull()
            main.post {
                if (version == generation) {
                    card?.let {
                        RemoteMedia.update(c, it, background = true)
                        val owner = read(c).optString("owner")
                        val signIns = it.optJSONArray("sign_ins")
                        if (owner.isNotBlank() && signIns != null && expiredOwner == null) {
                            for (i in 0 until signIns.length()) {
                                runCatching { notifyLogin(c, owner, UUID.fromString(signIns.getString(i)).toString()) }
                            }
                        }
                    }
                    expiredOwner?.let { owner ->
                        RemoteMedia.clear(c)
                        PushTransport.stop(c)
                        // Hide private cards until reauthenticated, preserving dismissal history.
                        val manager = c.getSystemService(NotificationManager::class.java)
                        for (card in manager.activeNotifications) {
                            if (card.id == job || card.id == idleId) manager.cancel(card.tag, card.id)
                        }
                        onUnauthorized?.invoke(owner)
                    }
                    if (result != null) render(c, result.first, result.second, pictures)
                }
                done()
            }
        }
    }

    internal fun previewBytes(encoded: String): ByteArray? = runCatching {
        if (encoded.length > 350000) return null
        val bytes = Base64.decode(encoded, Base64.DEFAULT)
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
        if (opts.outWidth !in 1..640 || opts.outHeight !in 1..360) return null
        bytes
    }.getOrNull()

    internal fun decodePreview(encoded: String): Bitmap? =
        previewBytes(encoded)?.let { BitmapFactory.decodeByteArray(it, 0, it.size) }

    private fun render(c: Context, owner: String, rows: JSONArray, pictures: Map<String, Bitmap> = emptyMap()) {
        val manager = c.getSystemService(NotificationManager::class.java)
        val prefs = c.getSharedPreferences(channel, Context.MODE_PRIVATE)
        val alerts = c.getSharedPreferences(idleChannel, Context.MODE_PRIVATE)
        val old = prefs.all
        val edit = prefs.edit().clear()
        val live = mutableSetOf<String>()
        val de = java.util.Locale.getDefault().language == "de"
        if (Build.VERSION.SDK_INT >= 26 && rows.length() > 0) {
            manager.createNotificationChannel(NotificationChannel(channel, if (de) "Spielsitzungen" else "Game sessions", NotificationManager.IMPORTANCE_LOW))
            manager.createNotificationChannel(NotificationChannel(idleChannel,
                if (de) "Inaktive Spielsitzungen" else "Idle games", NotificationManager.IMPORTANCE_DEFAULT))
        }
        for (i in 0 until rows.length()) {
            val row = rows.optJSONObject(i) ?: continue
            val sid = row.optString("session_id")
            if (sid.isBlank()) continue
            live.add(sid)
            val nonce = (old[sid] as? String)?.takeIf { it.startsWith("$owner/") } ?: "$owner/${UUID.randomUUID()}"
            edit.putString(sid, nonce)
            fun action(mode: String): PendingIntent {
                val intent = c.packageManager.getLaunchIntentForPackage(c.packageName)!!
                    .setAction("media.streamarr.game.$mode.$sid")
                    .setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_NEW_TASK)
                    .putExtra("gameSession", sid).putExtra("gameAction", mode).putExtra("gameNonce", nonce)
                return PendingIntent.getActivity(c, 0, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            }
            val count = row.optInt("devices")
            val here = sid == local
            val join = !here && count < 2
            val minutes = row.optInt("inactivity_minutes")
            val warned = alerts.getString(sid, null) == nonce
            val idle = GameNotificationPolicy.idle(row.optLong("input_idle_seconds", -1), minutes)
            if (idle == false && warned) {
                manager.cancel(sid, idleId)
                alerts.edit().remove(sid).apply()
            } else if (idle == true && !warned && NotificationManagerCompat.from(c).areNotificationsEnabled() &&
                (Build.VERSION.SDK_INT < 26 || manager.getNotificationChannel(idleChannel).importance != NotificationManager.IMPORTANCE_NONE)) {
                val message = if (de) "Seit mindestens $minutes Min. keine Eingabe."
                    else "No input for at least $minutes min."
                val reminder = NotificationCompat.Builder(c, idleChannel)
                    .setSmallIcon(android.R.drawable.ic_dialog_info)
                    .setContentTitle(row.optString("title")).setContentText(message)
                    .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
                    .setAutoCancel(true).setTimeoutAfter(1800000L)
                    .setContentIntent(action("open"))
                runCatching {
                    manager.notify(sid, idleId, reminder.build())
                    alerts.edit().putString(sid, nonce).apply()
                }
            }
            if (!GameNotificationPolicy.showOngoing(here, count)) {
                if (posted.remove(sid) != null || manager.activeNotifications.any { it.id == job && it.tag == sid })
                    manager.cancel(sid, job)
                continue
            }
            val status = when {
                count >= 2 -> if (de) "2 Geräte verbunden" else "2 devices connected"
                count == 0 -> if (de) "Zum Fortsetzen bereit" else "Ready to resume"
                else -> if (de) "Auf einem anderen Gerät" else "On another device"
            }
            val metrics = row.optJSONObject("context")
            val label = if (metrics != null && metrics.optString("resolution").isNotBlank())
                "$status · ${metrics.optString("resolution")} · ${metrics.optInt("fps")} FPS · ${metrics.optInt("ping")} ms"
                else status
            // Reposting an unchanged card collapses its action row on Pixel.
            val signature = listOf(nonce, label, here, row.optString("title"), row.optInt("pictureHash")).joinToString()
            val now = android.os.SystemClock.elapsedRealtime()
            val previous = posted[sid]
            if (previous?.first == signature && now - previous.second < 900000L &&
                manager.activeNotifications.any { it.id == job && it.tag == sid }) continue
            val n = NotificationCompat.Builder(c, channel)
                .setSmallIcon(android.R.drawable.ic_media_play).setContentTitle(row.optString("title"))
                .setContentText(label).setOngoing(true).setOnlyAlertOnce(true).setSilent(true)
                .setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setTimeoutAfter(1800000L)
                .setContentIntent(action(if (join) "join" else "open"))
            pictures[sid]?.let { picture ->
                n.setLargeIcon(picture)
                    .setStyle(NotificationCompat.BigPictureStyle()
                        .bigPicture(picture)
                        .bigLargeIcon(null as Bitmap?)
                        .setSummaryText(label))
                    .setPublicVersion(NotificationCompat.Builder(c, channel)
                        .setSmallIcon(android.R.drawable.ic_media_play)
                        .setContentTitle("Streamarr")
                        .setContentText(if (de) "Spielsitzung aktiv" else "Active game session")
                        .build())
            }
            if (join && count > 0) n.addAction(0, if (de) "Übernehmen" else "Take over", action("takeover"))
            if (join) n.addAction(0, if (count == 0) { if (de) "Fortsetzen" else "Resume" } else if (de) "Mitspielen" else "Join", action("join"))
            n.addAction(0, if (de) "Beenden" else "End game", action("stop"))
            runCatching {
                manager.notify(sid, job, n.build())
                posted[sid] = signature to now
            }
        }
        for (sid in old.keys - live) manager.cancel(sid, job)
        for (sid in alerts.all.keys - live) {
            manager.cancel(sid, idleId)
            alerts.edit().remove(sid).apply()
        }
        posted.keys.retainAll(live)
        edit.apply()
    }

    private const val loginChannel = "device_sign_ins"

    private fun notifyLogin(c: Context, owner: String, sid: String) {
        val manager = c.getSystemService(NotificationManager::class.java)
        val de = java.util.Locale.getDefault().language == "de"
        if (android.os.Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(NotificationChannel(loginChannel,
                if (de) "Anmeldungen" else "Sign-ins", NotificationManager.IMPORTANCE_DEFAULT))
        }
        val nonce = "$owner/${UUID.randomUUID()}"
        val intent = c.packageManager.getLaunchIntentForPackage(c.packageName) ?: return
        intent.setAction("media.streamarr.review.$sid")
            .setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_NEW_TASK)
            .putExtra("gameSession", sid).putExtra("gameAction", "review-device").putExtra("gameNonce", nonce)
        val action = PendingIntent.getActivity(c, 0, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val label = if (de) "Gerät prüfen" else "Review device"
        val notification = NotificationCompat.Builder(c, loginChannel)
            .setSmallIcon(android.R.drawable.ic_lock_lock)
            .setContentTitle(if (de) "Neues Gerät angemeldet" else "New device signed in")
            .setContentText(label).setContentIntent(action).addAction(0, label, action)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE).setAutoCancel(true).build()
        c.getSharedPreferences(loginChannel, Context.MODE_PRIVATE).edit().putString(sid, nonce).apply()
        manager.notify(sid, 74831, notification)
    }

    fun consume(c: Context, intent: Intent?): JSObject? {
        val sid = intent?.getStringExtra("gameSession") ?: return null
        val nonce = intent.getStringExtra("gameNonce") ?: return null
        intent.removeExtra("gameNonce")
        val review = intent.getStringExtra("gameAction") == "review-device"
        val prefs = c.getSharedPreferences(if (review) loginChannel else channel, Context.MODE_PRIVATE)
        if (prefs.getString(sid, null) != nonce) return null
        if (review) prefs.edit().remove(sid).apply()
        return JSObject().apply {
            put("session_id", sid)
            put("owner", nonce.substringBefore('/'))
            put("mode", intent.getStringExtra("gameAction"))
        }
    }
}

class GameSessionJob : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        GameSessions.refresh(applicationContext) { jobFinished(params, false) }
        return true
    }
    override fun onStopJob(params: JobParameters) = false
}
