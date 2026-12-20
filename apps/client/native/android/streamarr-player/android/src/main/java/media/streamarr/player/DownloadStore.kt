package media.streamarr.player

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.util.Log
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/**
 * Downloads on the device, in the app's own storage.
 *
 * # Why not `DownloadManager` (the platform one)
 *
 * It writes into shared storage, shows its own notification next to the playback one, and hands
 * back a content URI that needs its own permission dance. A download here belongs to the app and
 * to the server's offline list (`/devices/{guid}/offline-items`), which knows the status anyway —
 * a second progress/notification source would only disagree with it.
 *
 * # Storage location
 *
 * `filesDir` and not `getExternalFilesDir`: app-private storage cannot be read by other apps, is
 * not wiped by a media rescan, and needs no `WRITE_EXTERNAL_STORAGE` permission on any Android
 * version. The cost is that the files are invisible in a file manager, which is what "offline copy
 * of a rented film" should be.
 *
 * Downloads run on a single-threaded executor: one film at a time is the honest limit for a phone
 * on mobile data, and it makes the progress callbacks ordered without a queue.
 */
class DownloadStore(private val context: Context) {
    private val executor = Executors.newSingleThreadExecutor()

    fun unmeteredWifi(): Network? {
        val manager = context.getSystemService(ConnectivityManager::class.java) ?: return null
        val network = manager.activeNetwork ?: return null
        val caps = manager.getNetworkCapabilities(network) ?: return null
        return network.takeIf {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) &&
                caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
        }
    }

    private fun directory(): File = File(context.filesDir, "offline").apply { mkdirs() }

    /**
     * Name on disk: the media guid plus the URL's extension.
     *
     * Keyed by guid and not by title: titles contain slashes, colons and quotes, and a renamed
     * title would orphan the file. The extension is kept so the decoder and Media3's sniffing
     * agree about the container.
     */
    fun fileFor(mediaGuid: String, url: String): File {
        val extension = url.substringBefore('?').substringAfterLast('.', "")
            .takeIf { it.length in 2..5 && it.all(Char::isLetterOrDigit) } ?: "bin"
        return File(directory(), "$mediaGuid.$extension")
    }

    /** What is on disk, one entry per media item. */
    fun list(): List<Map<String, Any>> = directory().listFiles()?.filterNot { it.name.endsWith(".part") }?.sortedBy { it.name }?.map { file ->
        mapOf(
            "mediaGuid" to file.name.substringBefore('.'),
            "path" to file.absolutePath,
            "bytes" to file.length(),
        )
    } ?: emptyList()

    fun localPath(mediaGuid: String): String? =
        directory().listFiles()?.firstOrNull { !it.name.endsWith(".part") && it.name.startsWith("$mediaGuid.") }?.absolutePath

    fun delete(mediaGuid: String): Boolean =
        directory().listFiles()
            ?.filter { it.name.startsWith("$mediaGuid.") }
            ?.map { it.delete() }
            ?.any { it } ?: false

    /**
     * Downloads [url] to [mediaGuid]'s file and reports progress.
     *
     * Runs on the executor; `onDone`/`onError` are called from that thread, so the caller is
     * responsible for hopping to the UI thread before touching the bridge.
     */
    fun download(
        mediaGuid: String,
        url: String,
        headers: Map<String, String>,
        wifiOnly: Boolean = false,
        limitGB: Int = 10,
        onProgress: (downloaded: Long, total: Long) -> Unit,
        onDone: (path: String, bytes: Long) -> Unit,
        onError: (message: String) -> Unit,
    ) {
        executor.execute {
            val target = fileFor(mediaGuid, url)
            val temporary = File(target.absolutePath + ".part")
            try {
                val endpoint = URL(url)
                val raw = if (wifiOnly) {
                    if (target.isFile) {
                        onDone(target.absolutePath, target.length())
                        return@execute
                    }
                    val wifi = unmeteredWifi() ?: error("WLAN nicht verfügbar")
                    wifi.openConnection(endpoint)
                } else endpoint.openConnection()
                val connection = (raw as HttpURLConnection).apply {
                    headers.forEach { (key, value) -> setRequestProperty(key, value) }
                    instanceFollowRedirects = headers.isEmpty()
                    connectTimeout = 30_000
                    readTimeout = 30_000
                }
                try {
                    val code = connection.responseCode
                    if (code !in 200..299) {
                        onError("HTTP $code beim Laden von $mediaGuid")
                        return@execute
                    }
                    val total = connection.getHeaderField("Content-Length")?.toLongOrNull() ?: -1L
                    if (wifiOnly) {
                        val used = directory().listFiles()?.sumOf { it.length() } ?: error("Offline-Speicher")
                        check(total in 1..minOf(limitGB.coerceIn(1, 50) * 1_000_000_000L - used, directory().usableSpace - 1_000_000_000L)) {
                            "Speicherlimit für automatische Downloads"
                        }
                    }
                    var copied = 0L
                    var lastReported = -1L
                    connection.inputStream.use { input ->
                        FileOutputStream(temporary).use { output ->
                            val buffer = ByteArray(64 * 1024)
                            while (true) {
                                val read = input.read(buffer)
                                if (read <= 0) break
                                if (wifiOnly) check(copied + read <= total)
                                output.write(buffer, 0, read)
                                copied += read
                                // Percent granularity: a callback per buffer would wake the
                                // bridge thousands of times for a film.
                                val percent = if (total > 0) copied * 100 / total else 0L
                                if (percent != lastReported) {
                                    lastReported = percent
                                    onProgress(copied, total)
                                }
                            }
                        }
                    }
                    // Rename only after the bytes are complete: a half-written file under the
                    // final name would be offered as a finished download.
                    if (copied == 0L || (total >= 0 && copied != total)) {
                        temporary.delete()
                        onError("Unvollständiger Download")
                        return@execute
                    }
                    if (!temporary.renameTo(target)) {
                        temporary.delete()
                        onError("Konnte $temporary nicht nach $target umbenennen")
                        return@execute
                    }
                    onDone(target.absolutePath, copied)
                } finally {
                    connection.disconnect()
                }
            } catch (error: Exception) {
                Log.w(TAG, "Download von $mediaGuid fehlgeschlagen", error)
                temporary.delete()
                onError(error.message ?: error::class.java.simpleName)
            }
        }
    }

    companion object {
        private const val TAG = "StreamarrDownload"
    }
}
