package media.streamarr.player

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.getcapacitor.JSObject
import java.util.Locale
import java.util.UUID
import org.json.JSONArray

internal object InboxNotifications {
    private const val channel = "streamarr_messages"
    private const val messageId = 74832
    private val topics = mapOf(
        "requests" to ("Meine Anfragen" to "My requests"),
        "issues" to ("Meine Probleme" to "My issues"),
        "admin_requests" to ("Anfragen – Administration" to "Requests – Administration"),
        "admin_issues" to ("Probleme – Administration" to "Issues – Administration"),
    )

    fun registerChannels(context: Context, admin: Boolean) {
        if (Build.VERSION.SDK_INT < 26) return
        val manager = context.getSystemService(NotificationManager::class.java)
        val german = Locale.getDefault().language == "de"
        for ((topic, labels) in topics) {
            if (!admin && topic.startsWith("admin_")) continue
            manager.createNotificationChannel(NotificationChannel(
                "streamarr_$topic", if (german) labels.first else labels.second, NotificationManager.IMPORTANCE_DEFAULT
            ))
        }
    }

    private fun history(context: Context) = context.getSharedPreferences(channel, Context.MODE_PRIVATE)

    @Synchronized
    fun clear(context: Context) {
        history(context).edit().clear().apply()
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.activeNotifications.filter { it.id == messageId }.forEach {
            manager.cancel(it.tag, it.id)
        }
    }

    fun showReviews(context: Context, owner: String, reviews: JSONArray?) {
        if (reviews == null || owner.isBlank()) return
        for (index in 0 until reviews.length()) {
            val row = reviews.optJSONObject(index) ?: continue
            val topic = row.optString("topic").takeIf { it in topics } ?: continue
            val id = runCatching { UUID.fromString(row.getString("id")).toString() }.getOrNull() ?: continue
            show(context, id, row.optString("title"), row.optString("body"), topic, owner)
        }
    }

    @Synchronized
    fun show(context: Context, id: String?, title: String, body: String, topic: String? = null, owner: String? = null) {
        val manager = context.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(
                context, Manifest.permission.POST_NOTIFICATIONS
            ) != PackageManager.PERMISSION_GRANTED) return
        val review = topic?.takeIf { it in topics && !owner.isNullOrBlank() && !id.isNullOrBlank() }
        val channelId = if (review == null) channel else "streamarr_$review"
        if (Build.VERSION.SDK_INT >= 26) {
            if (review != null) {
                registerChannels(context, review.startsWith("admin_"))
            } else {
                val label = if (Locale.getDefault().language == "de") "Nachrichten" else "Messages"
                manager.createNotificationChannel(NotificationChannel(channel, label, NotificationManager.IMPORTANCE_DEFAULT))
            }
        }
        val intent = context.packageManager.getLaunchIntentForPackage(context.packageName) ?: return
        intent.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NEW_TASK)
        // WebSocket inbox events and Android wakes can arrive in either order.
        // Keep only opaque IDs and the allowed destination, even after dismissal.
        if (review != null && id != null) {
            val prefs = history(context)
            if (prefs.contains(id)) return
            val recent = prefs.getString("recent", "").orEmpty().split(',').filter { it.isNotEmpty() }
            val nonce = UUID.randomUUID().toString()
            prefs.edit().apply {
                recent.drop(63).forEach { remove(it) }
                putString("recent", (listOf(id) + recent.take(63)).joinToString(","))
                putString(id, "$owner/$review/$nonce")
            }.apply()
            intent.putExtra("reviewId", id).putExtra("reviewNonce", nonce)
            intent.action = context.packageName + ".REVIEW." + id
        }
        val open = PendingIntent.getActivity(context, messageId, intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val notification = NotificationCompat.Builder(context, channelId)
            .setSmallIcon(android.R.drawable.ic_dialog_email)
            .setContentTitle(title).setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setOnlyAlertOnce(true).setAutoCancel(true).setContentIntent(open).build()
        manager.notify(id ?: UUID.randomUUID().toString(), messageId, notification)
    }

    @Synchronized
    fun consume(context: Context, intent: Intent?): JSObject? {
        val id = intent?.getStringExtra("reviewId") ?: return null
        val nonce = intent.getStringExtra("reviewNonce") ?: return null
        intent.removeExtra("reviewNonce")
        val prefs = history(context)
        val target = prefs.getString(id, null)?.split('/') ?: return null
        if (target.size != 3 || target[2] != nonce || target[1] !in topics) return null
        prefs.edit().putString(id, "delivered").apply()
        return JSObject().apply {
            put("owner", target[0])
            put("mode", "inbox")
            put("topic", target[1])
        }
    }
}
