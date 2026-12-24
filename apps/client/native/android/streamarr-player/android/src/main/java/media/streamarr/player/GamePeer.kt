package media.streamarr.player

import android.content.Context
import android.graphics.Color
import android.media.MediaCodecList
import android.os.Build
import android.media.AudioAttributes
import org.webrtc.audio.JavaAudioDeviceModule
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.FrameLayout
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.getcapacitor.PluginCall
import org.json.JSONArray
import org.webrtc.*
import java.nio.ByteBuffer

/** Keep the last rendered buffer behind PiP until the next peer supplies video. */
internal class GameDisplay {
    private var egl: EglBase? = null
    var renderer: SurfaceViewRenderer? = null
        private set
    private var layer: FrameLayout? = null
    var videoSize: android.util.Size? = null
    val frames = GameFrames()

    // Owned by the game window. Peers share threads, EGL and the audio module
    // only when their decoder and playout settings match.
    private val factories = mutableMapOf<String, PeerConnectionFactory>()
    private val leases = mutableMapOf<String, Int>()
    private var latest: String? = null

    fun acquire(key: String, build: () -> PeerConnectionFactory): PeerConnectionFactory {
        val factory = factories.getOrPut(key, build)
        latest = key
        leases[key] = (leases[key] ?: 0) + 1
        prune()
        return factory
    }

    fun relinquish(key: String) {
        val users = leases.getValue(key)
        if (users == 1) leases.remove(key) else leases[key] = users - 1
        prune()
    }

    private fun prune() {
        for (key in factories.keys.toList())
            if (key != latest && key !in leases) factories.remove(key)?.dispose()
    }

    // Only the newest peer to deliver video may submit frames. An outgoing
    // decoder may still be draining while its replacement is negotiating.
    private var generation = 0L
    private var showing = 0L
    fun nextPeer() = ++generation

    @Synchronized fun present(source: Long, draw: () -> Unit) {
        if (source < showing) return
        showing = source
        draw()
    }

    fun context(): EglBase.Context = (egl ?: EglBase.create().also { egl = it }).eglBaseContext

    fun attach(web: WebView, context: EglBase.Context) {
        if (renderer != null) return
        frames.reset()
        val surface = SurfaceViewRenderer(web.context).also { renderer = it }
        surface.init(context, null, EglBase.CONFIG_PLAIN, GameDrawer(frames))
        surface.setScalingType(RendererCommon.ScalingType.SCALE_ASPECT_FIT)
        val frame = FrameLayout(web.context).also { layer = it }
        // EXACTLY on both axes overrides WebRTC's aspect-fit measurement.
        // Let the renderer measure within the screen and center the letterboxed frame.
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        frame.setBackgroundColor(Color.BLACK)
        frame.addView(surface, FrameLayout.LayoutParams(wrap, wrap, Gravity.CENTER))
        val parent = web.parent as ViewGroup
        // On reconnect an episode can already be playing below the WebView.
        val above = parent.findViewWithTag<android.view.View>(GAME_VIDEO_TAG) ?: web
        parent.addView(frame, parent.indexOfChild(above), ViewGroup.LayoutParams(-1, -1))
        web.setBackgroundColor(Color.TRANSPARENT)
    }

    fun release(web: WebView) {
        if (egl == null) return
        latest = null
        prune()
        renderer?.release()
        layer?.let { (it.parent as? ViewGroup)?.removeView(it) }
        if ((web.parent as? ViewGroup)?.findViewWithTag<android.view.View>(GAME_VIDEO_TAG) == null) {
            web.setBackgroundColor(Color.BLACK)
        }
        renderer = null
        videoSize = null
        layer = null
        egl?.release()
        egl = null
    }
}

/** Receive-only Coordinator peer. WebSocket, session ownership and controls stay in Vue. */
internal class GamePeer(
    val id: String,
    private val web: WebView,
    private val display: GameDisplay,
    private val emit: (JSObject) -> Unit
) : PeerConnection.Observer {
    private val main = Handler(Looper.getMainLooper())
    private var factoryKey: String? = null
    private val generation = display.nextPeer()
    private var audible = false
    private var peer: PeerConnection? = null
    private var motion: DataChannel? = null
    private var sequence = 0L
    private val settled = arrayOfNulls<Runnable>(4)
    private var input: DataChannel? = null
    private var audio: AudioTrack? = null
    private var gain = 1.0

    fun volume(call: PluginCall) {
        gain = call.data.optDouble("volume", 1.0).coerceIn(0.0, 1.0)
        if (audible) audio?.setVolume(gain)
    }
    private var pending: PluginCall? = null
    private var closed = false

    private fun post(action: () -> Unit) {
        main.post { if (!closed) action() }
    }

    private fun event(type: String, data: JSObject = JSObject()) {
        emit(data.put("type", type).put("id", id))
    }

    private var requestedFps = 60
    private var previousRate = 0
    @Volatile private var renderMs = -1.0
    private var sampled = 0

    fun displayRate(fps: Int) {
        requestedFps = fps.coerceIn(15, 240)
        if (Build.VERSION.SDK_INT < 30 || previousRate == requestedFps) return
        val surface = display.renderer?.holder?.surface ?: return
        if (!surface.isValid) return
        runCatching {
            surface.setFrameRate(requestedFps.toFloat(), android.view.Surface.FRAME_RATE_COMPATIBILITY_DEFAULT)
            previousRate = requestedFps
        }
    }

    fun open(call: PluginCall) {
        pending = call
        volume(call)
        val sdp = requireNotNull(call.getString("sdp"))
        val servers = call.getArray("iceServers") ?: JSArray()
        val config = PeerConnection.RTCConfiguration((0 until servers.length()).map { i ->
            val server = servers.getJSONObject(i)
            val urls = when (val value = server.get("urls")) {
                is JSONArray -> (0 until value.length()).map { value.getString(it) }
                else -> listOf(value.toString())
            }
            PeerConnection.IceServer.builder(urls).setUsername(server.optString("username"))
                .setPassword(server.optString("credential")).createIceServer()
        })
        config.sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
        if (call.getBoolean("preferWifi") == true) {
            config.networkPreference = PeerConnection.AdapterType.WIFI
            config.iceCheckIntervalWeakConnectivityMs = 25
        }
        initialize(web.context)
        val context = display.context()
        val fps = (call.getInt("fps") ?: 60).coerceIn(15, 240)
        // The Java receiver has no jitterBufferTarget. Bound WebRTC playout
        // per factory, before the decoder, without retaining its GL texture.
        val playout = when (call.getString("pacing")) {
            "fast" -> "min_ms:0,max_ms:0"
            "smooth" -> "min_ms:30,max_ms:80"
            else -> "min_ms:0,max_ms:${(1000 / fps).coerceAtLeast(10)}"
        }
        // The default 8 ms decode spacing is nearly an entire 120 Hz period.
        // Leave headroom for scheduling jitter and bound the queue in low-delay modes.
        val timing = if (fps >= 90 && call.getString("pacing") != "smooth")
            "WebRTC-ZeroPlayoutDelay/min_pacing:4ms,max_decode_queue_size:2/" else ""
        val key = "$fps/$playout/$timing"
        val rtc = display.acquire(key) {
            // The default WebRTC track routes to call volume. Games and Media3
            // use the same Android media volume with independent per-track gains.
            val device = JavaAudioDeviceModule.builder(web.context.applicationContext)
                // Avoid Android deep-buffer playback (hundreds of ms on Pixel speakers).
                .setUseLowLatency(true)
                .setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_GAME)
                    .setContentType(AudioAttributes.CONTENT_TYPE_UNKNOWN)
                    .build())
                .createAudioDeviceModule()
            try {
                PeerConnectionFactory.builder()
                    .setFieldTrials("WebRTC-ForcePlayoutDelay/$playout/$timing")
                    .setAudioDeviceModule(device)
                    .setVideoDecoderFactory(gameDecoderFactory(context, fps))
                    .createPeerConnectionFactory()
            } finally {
                device.release()
            }
        }
        factoryKey = key
        display.attach(web, context)
        displayRate(fps)
        val connection = checkNotNull(rtc.createPeerConnection(config, this)).also { peer = it }
        connection.setRemoteDescription(object : Negotiation() {
            override fun onSetSuccess() = post {
                connection.createAnswer(object : Negotiation() {
                    override fun onCreateSuccess(answer: SessionDescription) = post {
                        connection.setLocalDescription(object : Negotiation() {
                            override fun onSetSuccess() = post {
                                pending?.resolve(JSObject().put("sdp", answer.description))
                                pending = null
                            }
                        }, answer)
                    }
                }, MediaConstraints())
            }
        }, SessionDescription(SessionDescription.Type.OFFER, sdp))
    }

    private open inner class Negotiation : SdpObserver {
        override fun onCreateSuccess(answer: SessionDescription) = Unit
        override fun onSetSuccess() = Unit
        override fun onCreateFailure(error: String) = post { fail() }
        override fun onSetFailure(error: String) = post { fail() }
    }

    fun fail() {
        pending?.reject("Native WebRTC negotiation failed")
        pending = null
        close()
    }

    fun candidate(call: PluginCall) {
        peer?.addIceCandidate(IceCandidate(call.getString("sdpMid") ?: "",
            call.getInt("sdpMLineIndex") ?: 0, call.getString("candidate") ?: ""))
    }

    @Volatile private var probe: InputProbe? = null

    fun armProbe() {
        probe = InputProbe()
    }

    fun send(message: String, eventTime: Long = 0L): Boolean {
        val channel = input ?: return false
        if (closed || channel.state() != DataChannel.State.OPEN) return false
        probe?.input(message, eventTime)
        fun transmit(dc: DataChannel, text: String) =
            dc.send(DataChannel.Buffer(ByteBuffer.wrap(text.toByteArray()), false))
        if (!message.contains("\"gamepadaxis\"")) return transmit(channel, message)
        val axis = runCatching { org.json.JSONObject(message) }.getOrNull() ?: return false
        val stick = axis.optInt("stick", -1)
        val direction = axis.optInt("axis", -1)
        if (stick !in 0..1 || direction !in 0..1 || axis.optInt("player", 0) != 0)
            return transmit(channel, message)
        val index = stick * 2 + direction
        settled[index]?.let { main.removeCallbacks(it) }
        settled[index] = null
        val update = axis.put("seq", ++sequence).toString()
        val fast = motion
        if (axis.optDouble("value", 0.0) == 0.0 || fast == null ||
            fast.state() != DataChannel.State.OPEN || !transmit(fast, update))
            return transmit(channel, update)
        // Repair a lost last movement even if the player holds the stick still.
        val repair = Runnable {
            settled[index] = null
            if (!closed && channel.state() == DataChannel.State.OPEN) transmit(channel, update)
        }
        settled[index] = repair
        main.postDelayed(repair, 50)
        return true
    }

    fun stats(call: PluginCall, batteries: JSObject) {
        peer?.getStats { report ->
            val rows = JSArray()
            for (stat in report.statsMap.values) {
                if (stat.type !in listOf("inbound-rtp", "candidate-pair", "codec", "transport", "local-candidate", "remote-candidate")) continue
                val row = JSObject().put("id", stat.id).put("type", stat.type)
                for ((key, value) in stat.members) {
                    if (stat.type.endsWith("-candidate") && key != "candidateType") continue
                    if (stat.type == "transport" && key != "selectedCandidatePairId") continue
                    if (value is String || value is Number || value is Boolean) row.put(key, value)
                }
                val decoder = stat.members["decoderImplementation"] as? String
                if (decoder != null && Build.VERSION.SDK_INT >= 29) {
                    decoders.firstOrNull { it.name == decoder }?.let {
                        row.put("hardwareAccelerated", it.isHardwareAccelerated)
                    }
                }
                rows.put(row)
            }
            probe?.let {
                batteries.put("inputProbe", it.result())
                it.dispatchMs?.let { ms -> batteries.put("inputDispatchMs", ms) }
            }
            val sample = display.frames.sample()
            batteries.put("rendered", sample.rendered).put("renderSkipped", sample.skipped)
            sample.p95?.let { batteries.put("frameP95", it) }
            if (renderMs >= 0) batteries.put("renderMs", renderMs)
            call.resolve(batteries.put("rows", rows))
        } ?: call.reject("Peer closed")
    }

    override fun onAddTrack(receiver: RtpReceiver, streams: Array<MediaStream>) {
        when (val track = receiver.track()) {
            is VideoTrack -> post {
                val surface = display.renderer ?: return@post
                var width = 0
                var height = 0
                var first = true
                track.addSink { frame ->
                    display.present(generation) {
                        // A zero-size listener runs after EGL draws, without
                        // reading pixels back. Signal ready only at that boundary.
                        val opening = first
                        first = false
                        if (opening || sampled++ % 30 == 0) {
                            val submitted = System.nanoTime()
                            surface.addFrameListener({
                                renderMs = (System.nanoTime() - submitted) / 1e6
                                if (opening) {
                                    val gap = display.frames.lastIntervalMs()
                                    post {
                                        audible = true
                                        audio?.setVolume(gain)
                                        displayRate(requestedFps)
                                        val data = JSObject()
                                        gap?.let { data.put("gapMs", it) }
                                        event("frame", data)
                                    }
                                }
                            }, 0f)
                        }
                        probe?.sample(surface)
                        display.frames.submit()
                        surface.onFrame(frame)
                        if (frame.rotatedWidth != width || frame.rotatedHeight != height) {
                            width = frame.rotatedWidth
                            height = frame.rotatedHeight
                            val size = JSObject().put("width", width).put("height", height)
                            post {
                                display.videoSize = android.util.Size(size.getInt("width"), size.getInt("height"))
                                event("size", size)
                            }
                        }
                    }
                }
            }
            is AudioTrack -> post {
                audio = track
                track.setVolume(if (audible) gain else 0.0)
            }
        }
    }

    override fun onIceCandidate(candidate: IceCandidate) = post {
        event("ice", JSObject().put("candidate", candidate.sdp).put("sdpMLineIndex", candidate.sdpMLineIndex))
    }

    override fun onIceConnectionChange(state: PeerConnection.IceConnectionState) {
        if (state == PeerConnection.IceConnectionState.FAILED) post { event("failed") }
    }

    override fun onDataChannel(channel: DataChannel) = post {
        if (channel.label() == "motion") {
            motion?.dispose()
            motion = channel
        } else if (channel.label() != "input") {
            channel.dispose()
        } else {
            input = channel
            channel.registerObserver(object : DataChannel.Observer {
                override fun onBufferedAmountChange(bytes: Long) = Unit
                override fun onMessage(buffer: DataChannel.Buffer) = Unit
                override fun onStateChange() = post { channelState(channel) }
            })
            channelState(channel)
        }
    }

    private fun channelState(channel: DataChannel) {
        event("channel", JSObject().put("open", channel.state() == DataChannel.State.OPEN))
    }

    override fun onSignalingChange(state: PeerConnection.SignalingState) = Unit
    override fun onIceConnectionReceivingChange(receiving: Boolean) = Unit
    override fun onIceGatheringChange(state: PeerConnection.IceGatheringState) = Unit
    override fun onIceCandidatesRemoved(candidates: Array<IceCandidate>) = Unit
    override fun onAddStream(stream: MediaStream) = Unit
    override fun onRemoveStream(stream: MediaStream) = Unit
    override fun onRenegotiationNeeded() = Unit

    fun close() {
        if (closed) return
        closed = true
        probe = null
        pending?.reject("Peer closed")
        pending = null
        settled.filterNotNull().forEach { main.removeCallbacks(it) }
        motion?.dispose()
        motion = null
        input?.unregisterObserver()
        input?.dispose()
        audio = null
        peer?.dispose()
        factoryKey?.let(display::relinquish)
    }

    companion object {
        private var initialized = false
        @Synchronized private fun initialize(context: Context) {
            if (initialized) return
            PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions
                .builder(context.applicationContext).createInitializationOptions())
            initialized = true
        }

        private val decoders by lazy {
            MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos.filter { !it.isEncoder }
        }

        fun capabilities(context: Context, width: Int, height: Int, fps: Int): JSObject {
            val result = JSObject()
            if (Build.VERSION.SDK_INT < 29) return result
            initialize(context)
            val rtc = HardwareVideoDecoderFactory().supportedCodecs.map { it.name.uppercase() }
            for ((codec, mime) in mapOf("AV1" to "video/av01", "H265" to "video/hevc", "H264" to "video/avc")) {
                if (codec !in rtc) continue
                val decoder = decoders.firstOrNull { info ->
                    info.isHardwareAccelerated && mime in info.supportedTypes && runCatching {
                        val video = info.getCapabilitiesForType(mime).videoCapabilities!!
                        fun align(n: Int, step: Int) = ((n + step - 1) / step) * step
                        video.areSizeAndRateSupported(align(width, video.widthAlignment),
                            align(height, video.heightAlignment), fps.toDouble())
                    }.getOrDefault(false)
                }
                if (decoder != null) result.put(if (codec == "H265") "hevc" else codec.lowercase(), decoder.name)
            }
            return result
        }
    }
}
