package media.streamarr.player

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.Tracks
import androidx.media3.common.util.Util
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.datasource.ResolvingDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.audio.TeeAudioProcessor
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import org.json.JSONObject

/**
 * The decoder: Media3/ExoPlayer plus the surface it draws into.
 *
 * Kept separate from the bridge class so the state machine is testable without a Capacitor
 * runtime, and so the phase-2 change — moving playback into a `MediaSessionService` —
 * touches this file and one wiring point rather than every `@PluginMethod`.
 *
 * # What it deliberately does not emit
 *
 * `player:started` is not an event here. `load()` resolves with exactly that payload, and
 * the interface applies it directly; emitting it as well would make the reducer run twice
 * for one fact. Every other `player:*` name is emitted, because they arrive later.
 *
 * # Position reporting
 *
 * A 500 ms ticker while playing, rather than `onPositionDiscontinuity`: the interface needs
 * a position for the progress bar and for resume reporting, and both tolerate half a
 * second of staleness. Per-frame callbacks would wake the bridge 30–60 times a second for
 * a number only the UI reads.
 */
class PlayerEngine(
    private val context: Context,
    private val surface: PlayerSurface,
    private val emit: (name: String, payload: JSObject) -> Unit,
) {
    private val dialogue = DialogueMeter()
    private var player: ExoPlayer? = null
    private var timeline: Player? = null
    private var trackRevision = 0
    private var pendingAudioTrack: Int? = null
    private var streamRoute: StreamRoute? = null

    fun setStreamRoute(source: String, target: String) {
        streamRoute?.select(source, target)
    }

    private var loaded = false
    private var streamOffset = 0.0
    private var mediaDuration = 0.0
    private val handler = Handler(Looper.getMainLooper())

    private val ticker = object : Runnable {
        override fun run() {
            emitState()
            handler.postDelayed(this, TICK_MS)
        }
    }

    /**
     * Starts a playback and returns the `player:started` payload.
     *
     * Replaces whatever was playing: two `load()` calls in a row are a user changing their
     * mind, and keeping the old player alive would leave a second audio stream running
     * that nobody can see or stop.
     */
    fun load(request: PlaybackRequest): JSObject {
        // The player is no longer released here. It belongs to the foreground service now, and
        // rebuilding it on every `load()` would drop the notification, the audio focus and the
        // wake lock for a title change. Replacing the media source is the smaller move — and
        // it still guarantees one stream only, because there is exactly one player.
        loaded = false
        handler.removeCallbacks(ticker)

        // The data source is built explicitly so the request headers reach *every* fetch: the
        // HLS playlist, its segments and the key file. Without them the playlist parses and
        // the first segment answers 401 — measured on the device.
        val httpDataSourceFactory = DefaultHttpDataSource.Factory()
            .setUserAgent(Util.getUserAgent(context, "Streamarr"))
            .setDefaultRequestProperties(request.headers)
            // A transcode session redirects to its segment host; without this the redirect
            // target request loses the headers.
            .setAllowCrossProtocolRedirects(true)

        dialogue.enabled = false
        val created = playerOrCreate(request.gameOverlay)

        val durationMs = (request.mediaDuration * 1000).toLong()
        timeline = if (request.isTranscode && durationMs > 0) {
            val clock = StreamClock((request.streamOffset * 1000).toLong(), durationMs)
            StreamTimeline(created, clock) { target ->
                val wasPaused = !created.playWhenReady
                created.pause()
                emit("player:seek", JSObject().apply {
                    put("seconds", target / 1000.0)
                    put("paused", wasPaused)
                    put("itemGuid", request.itemGuid)
                })
            }
        } else created
        surface.attach(request).player = timeline
        val mediaItem = MediaItem.Builder()
            .setUri(request.url)
            .setMimeType(request.mimeType)
            // The title is not decoration: without `MediaMetadata` the foreground service has
            // nothing to announce. Measured — with an empty metadata the notification was never
            // posted, `startForeground` was therefore never called, and Android killed the app
            // with `ForegroundServiceDidNotStartInTimeException` five seconds into playback.
            .setMediaMetadata(
                MediaMetadata.Builder()
                    .setTitle(request.title ?: "Streamarr")
                    .build(),
            )
            // `mediaId` lives on the item, not on the metadata (verified by the compiler).
            .setMediaId(request.itemGuid ?: request.url)
            // An external subtitle rides along as a side-loaded configuration; without this the
            // only selectable subtitles are the ones inside the container.
            .setSubtitleConfigurations(
                request.subtitleDataUrl?.let { dataUrl ->
                    listOf(
                        MediaItem.SubtitleConfiguration.Builder(Uri.parse(dataUrl))
                            .setMimeType(MimeTypes.APPLICATION_SUBRIP)
                            .setLanguage(request.subtitleLanguage)
                            // Selected, so the viewer sees the subtitle they asked for without a
                            // second trip through the track menu.
                            .setSelectionFlags(C.SELECTION_FLAG_DEFAULT)
                            .build(),
                    )
                } ?: emptyList(),
            )
            .build()

        // Per load, not per player: the header set changes with every title. Building the
        // source here is what keeps the play token out of any long-lived object.
        //
        // Wrapped in `DefaultDataSource.Factory` so the scheme decides: http(s) keeps the
        // headers above, while file:// and content:// go to the local readers. Without the
        // wrapper every URI is fetched over HTTP — which would make a downloaded film
        // unreachable for exactly the reason it was downloaded.
        // Resolve every open (including Media3 retries) without replacing the source.
        // withUri preserves byte ranges, headers and the decoder's buffered samples.
        val route = StreamRoute(request.url)
        streamRoute = route
        val routedHttp = ResolvingDataSource.Factory(httpDataSourceFactory) { spec ->
            val original = spec.uri.toString()
            val resolved = route.resolve(original)
            if (resolved == original) spec else spec.withUri(Uri.parse(resolved))
        }
        val source = DefaultMediaSourceFactory(
            DefaultDataSource.Factory(context, routedHttp),
        ).createMediaSource(mediaItem)
        streamOffset = request.streamOffset
        mediaDuration = request.mediaDuration
        pendingAudioTrack = null
        created.trackSelectionParameters = created.trackSelectionParameters.buildUpon()
            .clearOverridesOfType(C.TRACK_TYPE_AUDIO)
            .setPreferredAudioLanguage(request.audioLanguage)
            .build()
        created.setMediaSource(source, request.localStartMs)
        pendingAudioTrack = request.audioTrack
        if (request.gameOverlay) created.volume = request.videoVolume
        created.prepare()
        created.playWhenReady = !request.startPaused
        player = created
        // Foreground service: the notification, the lock-screen controls and the reason the
        // decoder keeps running once the display is off. Started after `prepare()` so the
        // session has a media item to announce.
        PlaybackService.start(context)

        handler.removeCallbacks(ticker)
        handler.post(ticker)
        return request.summary().apply { put("fullscreen", surface.fullscreen) }
    }

    /** The current state, for a WebView that reloaded mid-playback. */
    fun state(): JSObject = statePayload()

    fun configure(options: JSObject) {
        if (options.optString("itemGuid") != player?.currentMediaItem?.mediaId) return
        if (options.has("duckGame")) dialogue.enabled = options.optBoolean("duckGame")
        surface.configure(options)
    }

    internal fun systemPip(content: PipContent) = surface.systemPip(content)

    fun toggleFullscreen() = surface.toggleFullscreen()

    fun metrics(): JSObject = JSObject().apply {
        val current = player ?: return@apply
        put("brightness", surface.brightness)
        put("panscan", if (surface.zoomed) 1 else 0)
        put("mute", if (current.volume == 0f) "yes" else "no")
        current.videoFormat?.let { video ->
            put("width", video.width.takeIf { it > 0 })
            put("height", video.height.takeIf { it > 0 })
            put("container-fps", video.frameRate.takeIf { it > 0 })
            put("video-format", video.sampleMimeType?.removePrefix("video/"))
            put("video-bitrate", video.bitrate.takeIf { it > 0 })
        }
        current.audioFormat?.let { audio ->
            put("audio-codec-name", audio.sampleMimeType?.removePrefix("audio/"))
            put("audio-params/channel-count", audio.channelCount.takeIf { it > 0 })
            put("audio-bitrate", audio.bitrate.takeIf { it > 0 })
        }
    }

    fun setVideoProperty(name: String, value: Any?): Boolean {
        val current = player ?: return false
        val number = (value as? Number)?.toFloat()?.takeIf { it.isFinite() }
        when (name) {
            "brightness" -> surface.brightness = number?.coerceIn(-100f, 100f)?.toInt() ?: return false
            "panscan" -> surface.zoom((number ?: return false) > 0)
            "mute" -> current.volume = if (value as? Boolean ?: return false) 0f else 1f
            "speed" -> current.setPlaybackSpeed(number?.coerceIn(0.25f, 4f) ?: return false)
            else -> return false
        }
        emitState()
        return true
    }

    fun setPaused(paused: Boolean) {
        val current = player ?: return
        if (paused) current.pause() else current.play()
        emitState()
    }

    fun seek(seconds: Double, relative: Boolean) {
        val current = timeline ?: return
        val target = (if (relative) current.currentPosition else 0L) + (seconds * 1000).toLong()
        current.seekTo(target.coerceAtLeast(0L))
        emitState()
    }

    /**
     * Selects a track, or hands the choice back to Media3.
     *
     * `trackId` is the id this engine produced in `tracks()` — the interface echoes it back
     * unchanged, so any scheme works as long as both sides agree. `null` means "automatic",
     * `"off"` means "no subtitles"; the two are distinct because a user who turned
     * subtitles off must not get Media3's own pick back at the next scene.
     */
    fun setTrack(type: String, trackId: Any?) {
        val current = player ?: return
        val trackType = when (type) {
            "video" -> C.TRACK_TYPE_VIDEO
            "audio" -> C.TRACK_TYPE_AUDIO
            "subtitle" -> C.TRACK_TYPE_TEXT
            else -> return
        }

        if (trackType == C.TRACK_TYPE_AUDIO) pendingAudioTrack = null
        val builder = current.trackSelectionParameters.buildUpon()

        if (trackType == C.TRACK_TYPE_TEXT && trackId == OFF) {
            builder.setTrackTypeDisabled(trackType, true)
            current.trackSelectionParameters = builder.build()
            emitState()
            return
        }

        builder.setTrackTypeDisabled(trackType, false)
        builder.clearOverridesOfType(trackType)

        val index = (trackId as? Number)?.toInt()
        if (index != null) {
            val entry = enumerateTracks(current, trackType).getOrNull(index) ?: return
            builder.addOverride(TrackSelectionOverride(entry.first.mediaTrackGroup, entry.second))
        }

        current.trackSelectionParameters = builder.build()
        emitState()
    }

    /** Only report a manual video choice when adaptive selection was overridden. */
    fun tracks(): JSObject {
        val current = player ?: return JSObject().apply {
            put("audio", JSArray())
            put("subtitles", JSArray())
            put("selectedAudio", JSONObject.NULL)
            put("selectedSubtitle", JSONObject.NULL)
        }

        return JSObject().apply {
            put("video", entries(current, C.TRACK_TYPE_VIDEO))
            put("selectedVideo", selectedId(current, C.TRACK_TYPE_VIDEO) ?: JSONObject.NULL)
            put("audio", entries(current, C.TRACK_TYPE_AUDIO))
            put("subtitles", entries(current, C.TRACK_TYPE_TEXT))
            // Explicit JSON null instead of a Kotlin null: the bridge serialises the payload
            // with org.json, where `put(key, null)` removes the key and the interface would
            // read `undefined` instead of "nothing selected".
            put("selectedAudio", selectedId(current, C.TRACK_TYPE_AUDIO) ?: JSONObject.NULL)
            put("selectedSubtitle", selectedId(current, C.TRACK_TYPE_TEXT) ?: JSONObject.NULL)
        }
    }

    /** Stops playback, releases the decoder and gives the interface its surface back. */
    fun stop() {
        val current = player
        val finalPosition = positionSeconds()
        releasePlayer(notify = false)
        surface.detach()
        if (current != null) {
            emit("player:stopped", JSObject().apply { put("position", finalPosition) })
        }
    }

    /** Releases everything. Called on `handleOnDestroy`, so no decoder outlives the app. */
    fun release() {
        releasePlayer(notify = false)
        surface.detach()
    }

    /**
     * Listens once per player, not once per `load()`.
     *
     * The player now outlives a playback, so attaching in `load()` would stack a listener per
     * title and emit every event once per watched film — a leak that shows up as duplicated
     * `player:state` events, not as a crash.
     */
    private fun attachListeners(player: ExoPlayer) {
        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                when (playbackState) {
                    Player.STATE_READY -> {
                        if (!loaded) {
                            loaded = true
                            emit("player:loaded", JSObject())
                        }
                        emitState()
                    }
                    Player.STATE_ENDED -> {
                        emit("player:ended", JSObject().apply { put("position", positionSeconds()) })
                        emitState()
                    }
                    else -> emitState()
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) = emitState()

            override fun onPlayerError(error: PlaybackException) {
                // Media3 reports the failure after `load()` already returned, so the
                // interface learns about it as an event — never as a rejected call it would
                // have to attribute to the wrong step.
                emit("player:error", JSObject().apply {
                    put("message", error.message ?: error.errorCodeName)
                    put("code", error.errorCode)
                    put("position", positionSeconds())
                    val http = error.cause as? androidx.media3.datasource.HttpDataSource.InvalidResponseCodeException
                    if (http != null) put("httpStatus", http.responseCode)
                })
                releasePlayer(notify = false)
                surface.detach()
            }

            override fun onTracksChanged(tracks: Tracks) {
                selectInitialAudio(player, tracks)
                trackRevision++
                emitState()
            }
        })
    }

    private fun selectInitialAudio(current: ExoPlayer, tracks: Tracks) {
        var index = pendingAudioTrack ?: return
        if (current !== player || !tracks.containsType(C.TRACK_TYPE_AUDIO)) return
        // Count unsupported streams too. Omitting them shifts the file index and
        // can pick the next language. Media3 falls back to the preferred language.
        pendingAudioTrack = null
        for (group in tracks.groups) {
            if (group.type != C.TRACK_TYPE_AUDIO) continue
            if (index < group.length) {
                if (group.isTrackSupported(index) && !group.isTrackSelected(index)) {
                    current.trackSelectionParameters = current.trackSelectionParameters.buildUpon()
                        .setOverrideForType(TrackSelectionOverride(group.mediaTrackGroup, index))
                        .build()
                }
                return
            }
            index -= group.length
        }
    }

    private fun releasePlayer(notify: Boolean) {
        pendingAudioTrack = null
        handler.removeCallbacks(ticker)
        val current = player
        player = null
        streamRoute = null
        timeline = null
        loaded = false
        if (current != null) {
            if (PlaybackHolder.session?.player === current) {
                // The service owns the lifecycle: its `onDestroy` releases player and session,
                // which is also what removes the notification.
                PlaybackService.stop(context)
            } else {
                current.release()
            }
            PlaybackHolder.player = null
            if (notify) emit("player:stopped", JSObject())
        }
    }

    /**
     * The one player of this process.
     *
     * Created on first use and handed to [PlaybackHolder], so the foreground service can
     * announce it and the surface can attach to it. The wake mode is what keeps decoding
     * alive with the display off — without it the CPU dozes within seconds and the film
     * stalls while the notification claims it is playing.
     */
    private fun playerOrCreate(overlay: Boolean): ExoPlayer =
        PlaybackHolder.player ?: ExoPlayer.Builder(context, if (!overlay) DefaultRenderersFactory(context)
        else object : DefaultRenderersFactory(context) {
            override fun buildAudioSink(context: Context, enableFloatOutput: Boolean, enableAudioTrackPlaybackParams: Boolean) =
                DefaultAudioSink.Builder(context)
                    .setEnableFloatOutput(enableFloatOutput)
                    .setEnableAudioTrackPlaybackParams(enableAudioTrackPlaybackParams)
                    .setAudioProcessors(arrayOf(TeeAudioProcessor(dialogue)))
                    .build()
        })
            .setSeekBackIncrementMs(10_000)
            .setSeekForwardIncrementMs(10_000)
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_MOVIE)
                    .build(),
                // Audio focus is not optional on a phone: a navigation prompt or a call has
                // to win, and a player that ignores it talks over the phone call.
                true,
            )
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
            .also { PlaybackHolder.player = it; attachListeners(it) }

    private fun emitState() = emit("player:state", statePayload())

    private fun statePayload(): JSObject {
        val current = player
        return JSObject().apply {
            put("position", positionSeconds())
            put("duration", durationSeconds())
            put("rate", current?.playbackParameters?.speed ?: 1f)
            put("tracks_revision", trackRevision)
            put("buffered_seconds", (current?.totalBufferedDuration ?: 0L).coerceAtLeast(0L) / 1000.0)
            put("dialogue", current?.isPlaying == true && (dialogue.active() || current.currentCues.cues.any { !it.text.isNullOrBlank() }))
            put("paused", current?.playWhenReady == false || current?.playbackState == Player.STATE_ENDED)
            put("ended", current?.playbackState == Player.STATE_ENDED)
            put("loaded", loaded)
        }
    }

    private fun positionSeconds(): Double {
        val current = player ?: return 0.0
        val ms = current.currentPosition
        return streamOffset + ms.coerceAtLeast(0L) / 1000.0
    }

    private fun durationSeconds(): Double {
        val current = player ?: return 0.0
        // An EVENT playlist only knows the duration encoded so far.
        if (mediaDuration > 0) return mediaDuration
        val ms = current.duration
        // `C.TIME_UNSET` for a live stream or a container without a duration; reporting a
        // negative duration would make the progress bar render backwards.
        return if (ms == C.TIME_UNSET || ms <= 0) 0.0 else streamOffset + ms / 1000.0
    }

    /** Track ids are positions in this list, so both sides enumerate identically. */
    private fun enumerateTracks(current: ExoPlayer, trackType: Int): List<Pair<Tracks.Group, Int>> {
        val entries = mutableListOf<Pair<Tracks.Group, Int>>()
        for (group in current.currentTracks.groups) {
            if (group.type != trackType) continue
            for (index in 0 until group.length) {
                if (group.isTrackSupported(index)) entries.add(group to index)
            }
        }
        return entries
    }

    private fun entries(current: ExoPlayer, trackType: Int): JSArray {
        val array = JSArray()
        enumerateTracks(current, trackType).forEachIndexed { id, entry ->
            val (group, index) = entry
            val format = group.getTrackFormat(index)
            array.put(JSObject().apply {
                put("id", id)
                put("label", if (trackType == C.TRACK_TYPE_VIDEO) {
                    videoTrackLabel(format.width, format.height, format.bitrate) ?: format.label
                } else format.label ?: format.language ?: "Track ${id + 1}")
                put("language", format.language)
                put("codec", format.sampleMimeType)
                // `external` marks a sidecar subtitle file, which the interface labels
                // differently from one inside the container.
                put("external", format.sampleMimeType == null)
                put("selected", group.isTrackSelected(index))
            })
        }
        return array
    }

    private fun selectedId(current: ExoPlayer, trackType: Int): Int? {
        enumerateTracks(current, trackType).forEachIndexed { id, entry ->
            if (trackType == C.TRACK_TYPE_VIDEO) {
                val override = current.trackSelectionParameters.overrides[entry.first.mediaTrackGroup]
                if (override?.trackIndices == listOf(entry.second)) return id
            } else if (entry.first.isTrackSelected(entry.second)) return id
        }
        return null
    }

    private companion object {
        /** How often the position is reported while playing. */
        const val TICK_MS = 500L

        /** Sentinel the interface uses for "subtitles off" (see `nativePlayerCapacitor.js`). */
        const val OFF = "off"
    }
}
