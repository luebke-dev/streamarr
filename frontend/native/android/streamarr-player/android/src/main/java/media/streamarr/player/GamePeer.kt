package media.streamarr.player

import android.graphics.Color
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

    fun context(): EglBase.Context = (egl ?: EglBase.create().also { egl = it }).eglBaseContext

    fun attach(web: WebView, context: EglBase.Context) {
        if (renderer != null) return
        val surface = SurfaceViewRenderer(web.context).also { renderer = it }
        surface.init(context, null)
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

/** Receive-only Lightrays peer. WebSocket, session ownership and controls stay in Vue. */
internal class GamePeer(
    val id: String,
    private val web: WebView,
    private val display: GameDisplay,
    private val emit: (JSObject) -> Unit
) : PeerConnection.Observer {
    private val main = Handler(Looper.getMainLooper())
    private var factory: PeerConnectionFactory? = null
    private var peer: PeerConnection? = null
    private var input: DataChannel? = null
    private var audio: AudioTrack? = null
    private var gain = 1.0

    fun volume(call: PluginCall) {
        gain = call.data.optDouble("volume", 1.0).coerceIn(0.0, 1.0)
        audio?.setVolume(gain)
    }
    private var pending: PluginCall? = null
    private var closed = false

    private fun post(action: () -> Unit) {
        main.post { if (!closed) action() }
    }

    private fun event(type: String, data: JSObject = JSObject()) {
        emit(data.put("type", type).put("id", id))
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
        if (!initialized) {
            PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions
                .builder(web.context.applicationContext).createInitializationOptions())
            initialized = true
        }
        val context = display.context()
        // The default WebRTC track routes to call volume. Games and Media3
        // use the same Android media volume with independent per-track gains.
        val device = JavaAudioDeviceModule.builder(web.context.applicationContext)
            .setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
                .build())
            .createAudioDeviceModule()
        val rtc = try {
            PeerConnectionFactory.builder()
                .setAudioDeviceModule(device)
                .setVideoDecoderFactory(DefaultVideoDecoderFactory(context))
                .createPeerConnectionFactory().also { factory = it }
        } finally {
            device.release()
        }
        display.attach(web, context)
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

    fun send(message: String): Boolean {
        val channel = input ?: return false
        return channel.state() == DataChannel.State.OPEN &&
            channel.send(DataChannel.Buffer(ByteBuffer.wrap(message.toByteArray()), false))
    }

    fun stats(call: PluginCall, batteries: JSObject) {
        peer?.getStats { report ->
            val rows = JSArray()
            for (stat in report.statsMap.values) {
                if (stat.type !in listOf("inbound-rtp", "candidate-pair", "codec")) continue
                val row = JSObject().put("id", stat.id).put("type", stat.type)
                for ((key, value) in stat.members) {
                    if (value is String || value is Number) row.put(key, value)
                }
                rows.put(row)
            }
            call.resolve(batteries.put("rows", rows))
        } ?: call.reject("Peer closed")
    }

    override fun onAddTrack(receiver: RtpReceiver, streams: Array<MediaStream>) {
        when (val track = receiver.track()) {
            is VideoTrack -> post {
                val surface = display.renderer ?: return@post
                var width = 0
                var height = 0
                // Renderer callbacks only fire once per surface. Signal the first
                // frame of each replacement track even if the size is unchanged.
                track.addSink { frame ->
                    surface.onFrame(frame)
                    if (frame.rotatedWidth != width || frame.rotatedHeight != height) {
                        val first = width == 0
                        width = frame.rotatedWidth
                        height = frame.rotatedHeight
                        val size = JSObject().put("width", width).put("height", height)
                        post {
                            display.videoSize = android.util.Size(size.getInt("width"), size.getInt("height"))
                            event("size", size)
                            if (first) event("frame")
                        }
                    }
                }
            }
            is AudioTrack -> post {
                audio = track
                track.setVolume(gain)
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
        if (channel.label() != "input") {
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
        pending?.reject("Peer closed")
        pending = null
        input?.unregisterObserver()
        input?.dispose()
        audio = null
        peer?.dispose()
        factory?.dispose()
    }

    companion object { private var initialized = false }
}
