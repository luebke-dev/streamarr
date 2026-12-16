package media.streamarr.player

import android.app.job.JobInfo
import android.app.job.JobScheduler
import android.content.ComponentName
import android.content.Context
import com.google.android.gms.tasks.Tasks
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import java.util.concurrent.TimeUnit

internal object PushTransport {
    const val name = "firebase"
    @Volatile var connected = false
    fun firebaseToken(c: Context): String? {
        checkNotNull(FirebaseApp.initializeApp(c))
        return Tasks.await(FirebaseMessaging.getInstance().token, 10, TimeUnit.SECONDS)
    }
    fun start(@Suppress("UNUSED_PARAMETER") c: Context) { connected = true }
    fun stop(@Suppress("UNUSED_PARAMETER") c: Context) { connected = false }
}

class SessionMessagingService : FirebaseMessagingService() {
    override fun onNewToken(token: String) {
        GameSessions.renewPush(applicationContext)
    }

    override fun onMessageReceived(message: RemoteMessage) {
        if (message.data["event"] != "game_sessions") return
        schedule()
    }

    override fun onDeletedMessages() = schedule()

    private fun schedule() {
        val c = applicationContext
        val scheduler = c.getSystemService(JobScheduler::class.java)
        scheduler.schedule(JobInfo.Builder(7248, ComponentName(c, GameSessionJob::class.java))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setOverrideDeadline(0).build())
    }
}
