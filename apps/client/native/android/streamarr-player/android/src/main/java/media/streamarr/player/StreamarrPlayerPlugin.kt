package media.streamarr.player

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Build
import android.media.AudioManager
import android.database.ContentObserver
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin

/**
 * The bridge between the web interface and the Android decoder.
 *
 * Every method is the mirror of one the desktop shell exposes, and the naming is chosen so
 * `src/platform/android/nativePlayerCapacitor.js` is a translation and not a second design:
 *
 *     load(stream) → play_media / open        stop()          → player_stop
 *     setPaused    → player_set_paused        seek()          → player_seek
 *     setTrack     → player_set_property      tracks()        → player_tracks
 *     capabilities → capabilities             state()         → (desktop has no equivalent)
 *
 * # Why everything runs on the UI thread
 *
 * ExoPlayer requires its thread to have a `Looper`, and the surface has to be added to the
 * view hierarchy there. The bridge dispatches calls on its own thread, so each method hops
 * over explicitly — a decoder built on the bridge thread would throw on the first frame.
 *
 * # What is missing on purpose
 *
 * Nothing structural: playback lives in `PlaybackService` (foreground, `MediaSession`), so
 * background audio, the notification and the lock-screen controls work. PiP is entered from
 * the activity, which the service keeps alive.
 * Offline copies live in [DownloadStore] and are keyed by media guid; the server's offline list
 * (`/devices/{guid}/offline-items`) records the result, never the file itself.
 */
@CapacitorPlugin(name = "StreamarrPlayer")
class StreamarrPlayerPlugin : Plugin() {
    private val login = EncryptedSessionFile("streamarr_login")

    @PluginMethod
    fun readSession(call: PluginCall) {
        val server = call.getString("server")
        val stored = try {
            login.read(context)
        } catch (_: java.io.FileNotFoundException) {
            return call.resolve(JSObject())
        } catch (_: Exception) {
            return call.reject("Session unavailable")
        }
        if (server?.startsWith("https://") != true || stored.optString("server") != server) {
            return call.resolve(JSObject())
        }
        call.resolve(JSObject(stored.toString()))
    }

    @PluginMethod
    fun saveSession(call: PluginCall) {
        val server = call.getString("server")
        val access = call.getString("access")
        val refresh = call.getString("refresh")
        if (server?.startsWith("https://") != true || access.isNullOrBlank() || refresh.isNullOrBlank()) {
            return call.reject("Invalid session")
        }
        try {
            login.save(context, org.json.JSONObject().put("server", server)
                .put("access", access).put("refresh", refresh))
            call.resolve()
        } catch (_: Exception) {
            call.reject("Cannot save session")
        }
    }

    @PluginMethod
    fun clearSession(call: PluginCall) {
        try {
            login.clear(context)
            call.resolve()
        } catch (_: Exception) {
            call.reject("Cannot clear session")
        }
    }


    private var asked = false
    private var localAudio: AudioSessionPlayer? = null
    private val renewGameAccess: (String) -> Unit = { owner ->
        notifyListeners("gameAccessExpired", JSObject().apply { put("owner", owner) })
    }

    override fun handleOnNewIntent(intent: android.content.Intent) {
        super.handleOnNewIntent(intent)
        GameSessions.consume(context, intent)?.let { notifyListeners("gameSession", it, true) }
    }

    @PluginMethod
    fun audioMedia(call: PluginCall) {
        val target = activity ?: return call.reject("No activity")
        target.runOnUiThread {
            var created = false
            runCatching {
                if (call.getString("key").isNullOrBlank()) {
                    clearAudio()
                    return@runCatching
                }
                // Video owns the same notification while its native player is loaded.
                if (PlaybackHolder.player != null) return@runCatching
                val current = localAudio?.takeIf { it === PlaybackHolder.audio }
                if (current != null) {
                    current.update(call.data)
                } else if (call.data.optBoolean("playing")) {
                    val audio = AudioSessionPlayer { key, command, seconds ->
                        notifyListeners("audio:command", JSObject().apply {
                            put("key", key)
                            put("command", command)
                            if (seconds != null) put("position", seconds)
                        })
                    }
                    audio.update(call.data)
                    localAudio = audio
                    PlaybackHolder.audio = audio
                    RemoteMedia.clear(context.applicationContext)
                    PlaybackService.start(context.applicationContext)
                    created = true
                }
            }.onSuccess {
                if (created) call.resolve(JSObject().apply { put("created", true) })
                else call.resolve()
            }.onFailure {
                clearAudio()
                call.reject("Audio controls unavailable", it as? Exception)
            }
        }
    }

    private fun clearAudio() {
        val audio = localAudio ?: return
        localAudio = null
        if (audio !== PlaybackHolder.audio) return
        PlaybackHolder.audio = null
        if (PlaybackHolder.session?.player === audio.controls) {
            if (PlaybackHolder.player == null) PlaybackService.stop(context.applicationContext)
        } else {
            audio.release()
        }
    }

    @PluginMethod
    fun remoteMedia(call: PluginCall) {
        activity.runOnUiThread {
            runCatching { RemoteMedia.update(context.applicationContext, call.data) }
                .onSuccess { call.resolve() }
                .onFailure { call.reject("Media controls unavailable") }
        }
    }

    @PluginMethod
    fun notifyInbox(call: PluginCall) {
        val body = call.getString("body") ?: return call.reject("Missing message")
        runCatching {
            InboxNotifications.show(context, call.getString("id"), call.getString("title") ?: "Streamarr",
                body, call.getString("topic"), call.getString("owner"))
        }.onSuccess { call.resolve() }.onFailure { call.reject("Notification unavailable") }
    }

    @PluginMethod
    fun watchGames(call: PluginCall) {
        activity.runOnUiThread {
            if (!asked && call.data.optString("owner").isNotEmpty()) {
                asked = true
                requestNotificationPermission()
            }
            GameSessions.consume(context, activity.intent)?.let { notifyListeners("gameSession", it, true) }
            GameSessions.onUnauthorized = renewGameAccess
            GameSessions.configure(context.applicationContext, call.data)
            call.resolve()
        }
    }

    private var engine: PlayerEngine? = null
    private var pad: GamePad? = null
    private var videoControls = false
    private var padTarget: String? = null

    /** Exactly one owner. A video playing over a game must never take its controller. */
    private fun updateControls(target: Activity, controllers: Int = 1) {
        val event = when {
            gameWindow != null -> "game:pad"
            videoControls -> "player:pad"
            else -> null
        }
        if (event == padTarget) return
        pad?.close()
        padTarget = event
        pad = event?.let { channel ->
            GamePad(target, if (gameWindow != null) controllers else 4) { notifyListeners(channel, it) }
        }
        observeVolume(event != null)
    }

    @PluginMethod
    fun gameRumble(call: PluginCall) {
        val target = activity ?: return call.reject("No activity")
        target.runOnUiThread {
            pad?.rumble(
                call.getInt("strength") ?: 0,
                call.getInt("duration") ?: 0,
                call.getBoolean("phone") == true,
            )
            call.resolve()
        }
    }

    @PluginMethod
    fun gameBatteryAccess(call: PluginCall) {
        val target = activity ?: return call.reject("No activity")
        target.runOnUiThread {
            if (pad != null && Build.VERSION.SDK_INT >= 31 &&
                target.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) {
                ActivityCompat.requestPermissions(target, arrayOf(Manifest.permission.BLUETOOTH_CONNECT), 7250)
            }
            call.resolve()
        }
    }

    fun padKey(event: android.view.KeyEvent) = systemPip == PipContent.NONE && pad?.key(event) == true
    fun padMotion(event: android.view.MotionEvent) = systemPip == PipContent.NONE && pad?.motion(event) == true

    override fun handleOnResume() {
        super.handleOnResume()
        RemoteMedia.foreground = true
        pad?.resume()
    }

    private var lens: android.widget.Magnifier? = null

    private fun hideLens() {
        if (Build.VERSION.SDK_INT >= 28) lens?.dismiss()
        lens = null
    }

    @PluginMethod
    fun gameLens(call: PluginCall) {
        val target = activity ?: return call.resolve()
        target.runOnUiThread {
            val surface = gameDisplay.renderer
            val x = call.getFloat("x")
            val y = call.getFloat("y")
            if (Build.VERSION.SDK_INT < 28 || surface == null || !surface.isShown ||
                !surface.holder.surface.isValid || systemPip != PipContent.NONE || gameWindow == null ||
                x == null || y == null || !target.hasWindowFocus()) {
                hideLens()
                return@runOnUiThread call.resolve()
            }
            val web = bridge.webView
            val location = IntArray(2)
            web.getLocationInWindow(location)
            val wx = location[0] + x * web.width
            val wy = location[1] + y * web.height
            surface.getLocationInWindow(location)
            val sx = (wx - location[0]).coerceIn(0f, surface.width.toFloat())
            val sy = (wy - location[1]).coerceIn(0f, surface.height.toFloat())
            val dp = web.resources.displayMetrics.density
            runCatching {
                val current = lens ?: (if (Build.VERSION.SDK_INT >= 29) {
                    android.widget.Magnifier.Builder(surface)
                        .setSize((216 * dp).toInt(), (104 * dp).toInt())
                        .setInitialZoom(2.5f).setCornerRadius(14 * dp).build()
                } else {
                    @Suppress("DEPRECATION")
                    android.widget.Magnifier(surface)
                }).also { lens = it }
                if (Build.VERSION.SDK_INT >= 29) {
                    val offset = if (sy < 162 * dp) 100 * dp else -100 * dp
                    current.show(sx, sy, sx, sy + offset)
                } else current.show(sx, sy)
                if (call.getBoolean("refresh") == true) current.update()
            }.onFailure { hideLens() }
            call.resolve()
        }
    }

    // A visible PiP WebView may never receive DOM blur or visibilitychange.
    private fun releaseInputs() {
        hideLens()
        padTarget?.let { notifyListeners(it, JSObject().put("reset", true)) }
    }

    override fun handleOnPause() {
        releaseInputs()
        pad?.pause()
        RemoteMedia.foreground = false
        super.handleOnPause()
    }

    private val audio by lazy { context.getSystemService(AudioManager::class.java) }
    private var lastStep = -1
    private var volumeObserver: ContentObserver? = null

    private fun volumeState(): JSObject {
        val stream = AudioManager.STREAM_MUSIC
        val step = audio.getStreamVolume(stream)
        val max = audio.getStreamMaxVolume(stream).coerceAtLeast(1)
        return JSObject().apply {
            put("step", step)
            put("max", max)
            put("fixed", audio.isVolumeFixed)
        }
    }

    private fun observeVolume(enabled: Boolean) {
        volumeObserver?.let { context.contentResolver.unregisterContentObserver(it) }
        volumeObserver = null
        lastStep = -1
        if (!enabled) return
        val observer = object : ContentObserver(Handler(Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean) {
                val state = volumeState()
                val step = state.getInt("step")
                if (step == lastStep) return
                lastStep = step
                notifyListeners("media:volume", state)
            }
        }
        context.contentResolver.registerContentObserver(Settings.System.CONTENT_URI, true, observer)
        volumeObserver = observer
        observer.onChange(false)
    }

    @PluginMethod
    fun mediaVolume(call: PluginCall) {
        val target = activity ?: return call.reject("No activity")
        target.runOnUiThread {
            val stream = AudioManager.STREAM_MUSIC
            val step = call.getInt("step") ?: call.data.optDouble("percent", Double.NaN)
                .takeIf { it.isFinite() }?.let { volumeStep(it, audio.getStreamMaxVolume(stream)) }
            if (step != null && (gameWindow != null || videoControls) && !audio.isVolumeFixed) {
                try {
                    audio.setStreamVolume(stream, step.coerceIn(0, audio.getStreamMaxVolume(stream)), 0)
                } catch (_: SecurityException) {
                    // Android may restrict changes while Do Not Disturb is active.
                }
            }
            call.resolve(volumeState())
        }
    }

    private var stopNetworkWatch: (() -> Unit)? = null

    private fun watchGameNetwork(activity: android.app.Activity) {
        if (android.os.Build.VERSION.SDK_INT < 24 || stopNetworkWatch != null) return
        val cm = activity.getSystemService(android.net.ConnectivityManager::class.java)
        val callback = object : android.net.ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: android.net.Network) {
                activity.runOnUiThread {
                    if (gameWindow != null && cm.activeNetwork == network)
                        notifyListeners("game:network", JSObject())
                }
            }
        }
        runCatching { cm.registerDefaultNetworkCallback(callback) }.onSuccess {
            stopNetworkWatch = { runCatching { cm.unregisterNetworkCallback(callback) } }
        }
    }

    private var gameWindow: PlaybackWindow? = null
    private var gamePeer: GamePeer? = null
    private var outgoingPeer: GamePeer? = null

    private fun closeGamePeers() {
        outgoingPeer?.close()
        outgoingPeer = null
        gamePeer?.close()
        gamePeer = null
    }
    private val gameDisplay = GameDisplay()
    private var systemPip = PipContent.NONE
    private var webGameReady = false

    @PluginMethod
    fun webGameReady(call: PluginCall) {
        val target = activity ?: return call.reject("No activity")
        target.runOnUiThread {
            webGameReady = gameWindow != null && call.getBoolean("ready") == true
            call.resolve()
        }
    }

    @PluginMethod
    fun enterVideoPip(call: PluginCall) {
        withPlayer(call) {
            if (videoControls && gameWindow == null) enterPictureInPicture(explicitVideo = true)
            call.resolve(JSObject().put("active", systemPip == PipContent.VIDEO))
        }
    }

    fun enterPictureInPicture() = enterPictureInPicture(explicitVideo = false)

    private fun enterPictureInPicture(explicitVideo: Boolean) {
        releaseInputs()
        val target = activity ?: return
        if (systemPip != PipContent.NONE) return
        val player = PlaybackHolder.player
        val gameSize = gameDisplay.videoSize
        val game = gameWindow != null
        // An explicit press may keep a paused picture. Leaving the app must not do that.
        val content = pipContent(
            player != null && (player.isPlaying || explicitVideo),
            game && (gameSize != null || webGameReady),
        )
        if (content == PipContent.NONE) return
        val video = if (content == PipContent.VIDEO) player?.videoSize else null
        val web = bridge.webView
        systemPip = content
        engine?.systemPip(content)
        // Keep the WebView attached so playback state and game signalling survive.
        if (content == PipContent.GAME && webGameReady) {
            web.evaluateJavascript("document.body.classList.add('game-system-pip')", null)
        } else web.alpha = 0f
        if (!PipSupport.enter(target, video?.width ?: gameSize?.width ?: web.width,
                video?.height ?: gameSize?.height ?: web.height)) systemPipChanged(false)
    }

    fun systemPipChanged(active: Boolean) {
        if (active) return releaseInputs()
        if (systemPip == PipContent.NONE) return
        systemPip = PipContent.NONE
        val web = bridge.webView
        web.alpha = 1f
        web.evaluateJavascript("document.body.classList.remove('game-system-pip')", null)
        engine?.systemPip(PipContent.NONE)
    }


    @PluginMethod
    fun gameRtc(call: PluginCall) {
        val target = activity ?: return call.reject("No activity")
        if (call.getString("action") == "network") {
            val cm = target.getSystemService(android.net.ConnectivityManager::class.java)
            val active = cm.activeNetwork
            val caps = cm.getNetworkCapabilities(active)
            val info = JSObject().put("id", active?.networkHandle?.toString())
            caps.streamTransport()?.let { info.put("network", it) }
            if (caps?.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI) == true)
                info.put("frequency", wifiFrequency(target, caps))
            if (caps?.hasTransport(android.net.NetworkCapabilities.TRANSPORT_ETHERNET) == true)
                info.put("ethernet", true)
            return call.resolve(info)
        }
        if (call.getString("action") == "capabilities") {
            val codecs = runCatching {
                GamePeer.capabilities(target, call.getInt("width") ?: 1280,
                    call.getInt("height") ?: 720, call.getInt("fps") ?: 60)
            }.getOrDefault(JSObject())
            return call.resolve(codecs)
        }
        val id = call.getString("id") ?: return call.reject("Missing peer id")
        target.runOnUiThread {
            if (call.getString("action") == "open") {
                if (gameWindow == null) return@runOnUiThread call.reject("Game mode inactive")
                outgoingPeer?.close()
                outgoingPeer = gamePeer?.takeIf { it.id == call.getString("previousId") }
                if (outgoingPeer == null) gamePeer?.close()
                val next = GamePeer(id, bridge.webView, gameDisplay) { notifyListeners("game:rtc", it) }
                gamePeer = next
                try {
                    next.open(call)
                } catch (_: Exception) {
                    next.fail()
                } catch (_: LinkageError) {
                    next.fail()
                }
                return@runOnUiThread
            }
            if (call.getString("action") == "close" && outgoingPeer?.id == id) {
                outgoingPeer?.close()
                outgoingPeer = null
                return@runOnUiThread call.resolve()
            }
            val current = gamePeer?.takeIf { it.id == id }
                ?: return@runOnUiThread call.reject("Peer closed")
            when (call.getString("action")) {
                "inputProbe" -> current.armProbe()
                "displayRate" -> current.displayRate(call.getInt("fps") ?: 60)
                "volume" -> current.volume(call)
                "ice" -> current.candidate(call)
                "stats" -> return@runOnUiThread current.stats(call, pad?.batteries() ?: JSObject())
                "sendPad" -> {
                    val messages = call.getArray("messages")
                        ?: return@runOnUiThread call.reject("Missing pad state")
                    val eventTime = call.data.optLong("eventTime", 0L)
                    var sent = 0
                    while (sent < messages.length() && current.send(messages.optString(sent), eventTime)) sent++
                    return@runOnUiThread call.resolve(JSObject().put("sent", sent))
                }
                "send" -> if (!current.send(call.getString("message") ?: "")) {
                    return@runOnUiThread call.reject("Input unavailable")
                }
                "close" -> {
                    current.close()
                    gamePeer = null
                }
                else -> return@runOnUiThread call.reject("Unknown peer action")
            }
            call.resolve()
        }
    }


    @PluginMethod
    fun setGameMode(call: PluginCall) {
        val target = activity ?: return call.reject("Keine aktive Oberfläche")
        val enabled = call.getBoolean("enabled") ?: return call.reject("enabled fehlt")
        target.runOnUiThread {
            // Only joystick motion bypasses Android's frame batching. Leave
            // WebView scrolling and touch resampling alone.
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                bridge.webView.requestUnbufferedDispatch(
                    if (enabled) android.view.InputDevice.SOURCE_CLASS_JOYSTICK
                    else android.view.InputDevice.SOURCE_CLASS_NONE
                )
            }
            if (enabled) {
                val current = gameWindow ?: PlaybackWindow(target, bridge).also { gameWindow = it }
                current.enter()
                watchGameNetwork(target)
            } else {
                systemPipChanged(false)
                webGameReady = false
                closeGamePeers()
                hideLens()
                gameDisplay.release(bridge.webView)
                stopNetworkWatch?.invoke()
                stopNetworkWatch = null
                gameWindow?.exit()
                gameWindow = null
            }
            updateControls(target, call.getInt("controllers") ?: 1)
            call.resolve()
        }
    }


    /** App-storage downloads. Lazy: a plugin that never downloads never touches the disk. */
    private val downloads by lazy { DownloadStore(context) }

    /**
     * What this device decodes, from MediaCodec — not from the WebView's codec list.
     *
     * Does not need the UI thread: it touches no player and no view.
     */
    @PluginMethod
    fun capabilities(call: PluginCall) {
        call.resolve(CapabilityProbe.snapshot(context))
    }

    /** Plays a stream the web layer resolved. Resolves with the `player:started` payload. */
    @PluginMethod
    fun load(call: PluginCall) {
        val request = PlaybackRequest.from(call.data)
        if (request == null) {
            // Not repaired and not guessed: without a URL there is nothing to play, and
            // playing "something" would show the user the wrong item instead of an error.
            call.reject("Kein Stream übergeben: 'url' fehlt.")
            return
        }
        withPlayer(call) { player ->
            if (request.gameOverlay && gameWindow == null) return@withPlayer call.reject("Game mode inactive")
            requestNotificationPermission()
            call.resolve(player.load(request))
        }
    }

    /**
     * Asks for `POST_NOTIFICATIONS` the first time something plays.
     *
     * Android 13 refuses to *show* a notification without it — the foreground service still
     * runs, so the film keeps playing, but the lock screen stays empty and the user has no way
     * to pause from outside the app. Asked here rather than at startup because the permission
     * only means something once there is something to control.
     */
    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val target = activity ?: return
        val granted = ContextCompat.checkSelfPermission(
            target,
            Manifest.permission.POST_NOTIFICATIONS,
        ) == PackageManager.PERMISSION_GRANTED
        if (!granted) {
            ActivityCompat.requestPermissions(
                target,
                arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                NOTIFICATION_REQUEST,
            )
        }
    }

    private companion object {
        const val NOTIFICATION_REQUEST = 4321
    }

    /** The current state, for an interface that reloaded while the video kept playing. */
    @PluginMethod
    fun state(call: PluginCall) {
        withPlayer(call) { player -> call.resolve(player.state()) }
    }

    @PluginMethod
    fun stop(call: PluginCall) {
        withPlayer(call) { player ->
            // The interface needs the position a stop reached: that is what the shell
            // reports to the server, and losing it would restart the item at the last
            // ten-second progress tick.
            val position = player.state().optDouble("position", 0.0)
            player.stop()
            call.resolve(JSObject().apply { put("position", position) })
        }
    }

    @PluginMethod
    fun setPaused(call: PluginCall) {
        val paused = call.data.optBoolean("paused", false)
        withPlayer(call) { player ->
            player.setPaused(paused)
            call.resolve()
        }
    }

    @PluginMethod
    fun setStreamRoute(call: PluginCall) {
        withPlayer(call) { player ->
            player.setStreamRoute(call.data.optString("source"), call.data.optString("target"))
            call.resolve()
        }
    }

    @PluginMethod
    fun playbackExtras(call: PluginCall) {
        withPlayer(call) { player ->
            player.configure(call.data)
            call.resolve()
        }
    }

    @PluginMethod
    fun videoMetrics(call: PluginCall) {
        withPlayer(call) { player ->
            call.resolve(player.metrics().apply {
                put("mediaVolume", volumeState())
                put("pipSupported", videoControls && activity?.let(PipSupport::available) == true)
            })
        }
    }

    @PluginMethod
    fun videoProperty(call: PluginCall) {
        withPlayer(call) { player ->
            if (videoControls && player.setVideoProperty(call.data.optString("name"), call.data.opt("value"))) {
                call.resolve()
            } else call.reject("Unsupported video property")
        }
    }

    @PluginMethod
    fun toggleFullscreen(call: PluginCall) {
        withPlayer(call) { player -> call.resolve(JSObject().put("fullscreen", player.toggleFullscreen())) }
    }

    @PluginMethod
    fun seek(call: PluginCall) {
        val seconds = call.data.optDouble("seconds", 0.0)
        val relative = call.data.optBoolean("relative", false)
        withPlayer(call) { player ->
            player.seek(seconds, relative)
            call.resolve()
        }
    }

    /**
     * Selects a video, audio or subtitle track.
     *
     * `trackId` is nullable by contract: `null` means "let Media3 choose" and is carried as
     * JSON null, while `"off"` disables subtitles entirely. The two are not the same
     * request, and collapsing them would turn subtitles back on for a user who just turned
     * them off.
     */
    @PluginMethod
    fun setTrack(call: PluginCall) {
        val type = call.data.optString("type", "")
        val trackId = if (call.data.isNull("trackId")) null else call.data.opt("trackId")
        withPlayer(call) { player ->
            if (type != "audio" && type != "subtitle" && type != "video") {
                call.reject("Unbekannter Spurtyp: '$type' (erwartet: audio, subtitle, video).")
                return@withPlayer
            }
            player.setTrack(type, trackId)
            call.resolve()
        }
    }

    /** The audio and subtitle tracks Media3 resolved after demuxing. */
    @PluginMethod
    fun tracks(call: PluginCall) {
        withPlayer(call) { player -> call.resolve(player.tracks()) }
    }

    // --- Offline copies -------------------------------------------------------------------

    /**
     * Downloads one media item into app storage and reports progress as events.
     *
     * Resolves immediately: the interface must not wait for a 40-minute film. The three
     * `download:*` events are the only truthful progress source, because the server's offline
     * list is what records the *result* (`/devices/{guid}/offline-items`).
     */
    @PluginMethod
    fun prefetchAvailable(call: PluginCall) {
        call.resolve(JSObject().apply { put("available", downloads.unmeteredWifi() != null) })
    }

    @PluginMethod
    fun download(call: PluginCall) {
        val mediaGuid = call.getString("mediaGuid")
        val url = call.getString("url")
        if (mediaGuid == null || !mediaGuid.matches(Regex("[a-zA-Z0-9_-]+")) || url.isNullOrBlank()) {
            call.reject("Download braucht 'mediaGuid' und 'url'.")
            return
        }
        val headers = PlaybackRequest.readHeaders(call.data)

        downloads.download(
            limitGB = call.getInt("limitGB", 10) ?: 10,
            wifiOnly = call.getBoolean("wifiOnly", false) == true,
            mediaGuid = mediaGuid,
            url = url,
            headers = headers,
            onProgress = { done, total ->
                emitToWeb(
                    "download:progress",
                    JSObject().apply {
                        put("mediaGuid", mediaGuid)
                        put("downloaded", done)
                        put("total", total)
                    },
                )
            },
            onDone = { path, bytes ->
                emitToWeb(
                    "download:done",
                    JSObject().apply {
                        put("mediaGuid", mediaGuid)
                        put("path", path)
                        put("bytes", bytes)
                    },
                )
            },
            onError = { message ->
                emitToWeb(
                    "download:error",
                    JSObject().apply {
                        put("mediaGuid", mediaGuid)
                        put("message", message)
                    },
                )
            },
        )
        call.resolve(JSObject().apply { put("started", true) })
    }

    /** What is on this device, so the interface can mark titles as available offline. */
    @PluginMethod
    fun downloads(call: PluginCall) {
        val items = JSArray()
        downloads.list().forEach { entry ->
            items.put(JSObject().apply { entry.forEach { (key, value) -> put(key, value) } })
        }
        call.resolve(JSObject().apply { put("items", items) })
    }

    @PluginMethod
    fun deleteDownload(call: PluginCall) {
        val mediaGuid = call.getString("mediaGuid")
        if (mediaGuid.isNullOrBlank()) {
            call.reject("Löschen braucht 'mediaGuid'.")
            return
        }
        call.resolve(JSObject().apply { put("deleted", downloads.delete(mediaGuid)) })
    }

    /** The local path for a downloaded item, or `null`. Used to play without a network. */
    @PluginMethod
    fun localFile(call: PluginCall) {
        val mediaGuid = call.getString("mediaGuid")
        if (mediaGuid.isNullOrBlank()) {
            call.reject("Abfrage braucht 'mediaGuid'.")
            return
        }
        call.resolve(JSObject().apply { put("path", downloads.localPath(mediaGuid)) })
    }

    /**
     * Event emission from a worker thread has to hop to the UI thread first.
     *
     * Takes a ready payload rather than a builder: the download callbacks run on the download
     * executor, and building the object on the way is the caller's business — a lambda without
     * a receiver is a lambda whose `this` is the plugin, not a `JSObject`.
     */
    private fun emitToWeb(name: String, payload: JSObject) {
        activity?.runOnUiThread { notifyListeners(name, payload) }
    }

    override fun handleOnDestroy() {
        RemoteMedia.detach(context.applicationContext)
        stopNetworkWatch?.invoke()
        stopNetworkWatch = null
        // Released here and not only in `stop()`: an app that is killed from the recents
        // list never calls `stop()`, and a decoder that outlives its activity keeps the
        // audio hardware open.
        val previous = engine
        activity?.runOnUiThread {
            if (GameSessions.onUnauthorized === renewGameAccess) GameSessions.onUnauthorized = null
            clearAudio()
            observeVolume(false)
            closeGamePeers()
            pad?.close()
            pad = null
            padTarget = null
            hideLens()
            gameDisplay.release(bridge.webView)
            gameWindow?.exit()
            gameWindow = null
            previous?.release()
        }
        engine = null
        super.handleOnDestroy()
    }

    /**
     * Runs `block` on the UI thread with the engine, or rejects the call when there is no
     * activity to draw into.
     */
    private fun withPlayer(call: PluginCall, block: (PlayerEngine) -> Unit) {
        val target = activity
        if (target == null) {
            call.reject("Keine Activity: der Player braucht eine Oberfläche zum Zeichnen.")
            return
        }
        target.runOnUiThread {
            try {
                block(engineFor(target))
            } catch (error: Exception) {
                // The bridge would otherwise swallow the exception and the promise would
                // never settle — an interface stuck on a spinner with no explanation.
                call.reject(error.message ?: "Player-Fehler", error)
            }
        }
    }

    private fun engineFor(target: Activity): PlayerEngine {
        engine?.let { return it }
        val created = PlayerEngine(
            context = target.applicationContext,
            surface = PlayerSurface(target, bridge.webView) { active ->
                videoControls = active
                updateControls(target)
            },
            emit = { name, payload -> notifyListeners(name, payload) },
        )
        engine = created
        return created
    }
}
