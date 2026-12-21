package media.streamarr.player

import android.app.*
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import okhttp3.*
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlin.random.Random

internal object PushTransport {
    const val name = "direct"
    @Volatile var connected = false
    fun firebaseToken(@Suppress("UNUSED_PARAMETER") context: Context): String? = null
    fun start(c: Context) {
        runCatching { ContextCompat.startForegroundService(c, Intent(c, SessionSocketService::class.java)) }
    }
    fun stop(c: Context) { c.stopService(Intent(c, SessionSocketService::class.java)) }
}

class SessionSocketService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .pingInterval(30, TimeUnit.SECONDS).build()
    private var socket: WebSocket? = null
    private var current = ""
    private var delay = 1000L
    private var running = false
    private val reconnect = Runnable { connect() }

    override fun onBind(intent: Intent?) = null
    override fun onCreate() {
        super.onCreate()
        running = true
        val id = "session_connection"
        val de = Locale.getDefault().language == "de"
        val title = if (de) "Direktverbindung" else "Direct connection"
        if (Build.VERSION.SDK_INT >= 26) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(id, title, NotificationManager.IMPORTANCE_MIN))
        }
        val notice = NotificationCompat.Builder(this, id).setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("Streamarr · $title")
            .setContentText(if (de) "Aktualisierungen für Sitzungen" else "Session updates")
            .setOngoing(true).setSilent(true).setShowWhen(false)
        packageManager.getLaunchIntentForPackage(packageName)?.let {
            notice.setContentIntent(PendingIntent.getActivity(this, 7247, it, PendingIntent.FLAG_IMMUTABLE))
        }
        startForeground(7247, notice.build())
    }
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        connect()
        return START_STICKY
    }
    private fun connect() {
        main.removeCallbacks(reconnect)
        GameSessions.readPush(applicationContext) { data ->
            if (!running) return@readPush
            if (data == null) { stopSelf(); return@readPush }
            val key = data.getString("pushToken")
            if (key == current && socket != null) return@readPush
            current = key
            disconnect()
            val request = Request.Builder().url(GamePush.url(applicationContext, data) + "/ws")
                .header("Authorization", "Push $key").build()
            socket = client.newWebSocket(request, object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, text: String) {
                    main.post {
                        if (socket != webSocket) return@post
                        delay = 1000L
                        PushTransport.connected = true
                        if (text == "sync") GameSessions.refresh(applicationContext) {}
                    }
                }
                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(code, null)
                    retry(webSocket)
                }
                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = retry(webSocket)
            })
        }
    }
    private fun retry(ws: WebSocket) {
        main.post {
            if (!running || socket != ws) return@post
            disconnect()
            main.postDelayed(reconnect, delay + Random.nextLong(500))
            delay = (delay * 2).coerceAtMost(60000)
        }
    }
    private fun disconnect() {
        PushTransport.connected = false
        socket?.cancel()
        socket = null
    }
    override fun onDestroy() {
        running = false
        main.removeCallbacksAndMessages(null)
        disconnect()
        super.onDestroy()
    }
}
