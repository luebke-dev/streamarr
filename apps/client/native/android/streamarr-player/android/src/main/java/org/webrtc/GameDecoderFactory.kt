// WebRTC exposes the MediaCodec configuration hook only inside this package.
// Keep the SDK-specific adapter here and retain its default software fallback.
package org.webrtc

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaCodecList
import android.media.MediaCrypto
import android.media.MediaFormat
import android.os.Build
import android.view.Surface

internal fun gameDecoderFactory(context: EglBase.Context, fps: Int): VideoDecoderFactory {
    if (Build.VERSION.SDK_INT < 30) return DefaultVideoDecoderFactory(context)
    val hardware = HardwareVideoDecoderFactory(context)
    return DefaultVideoDecoderFactory(object : VideoDecoderFactory {
        override fun getSupportedCodecs(): Array<VideoCodecInfo> = hardware.supportedCodecs

        override fun createDecoder(info: VideoCodecInfo): VideoDecoder? {
            val stock = hardware.createDecoder(info) ?: return null
            return runCatching {
                val name = stock.implementationName
                val type = VideoCodecMimeType.valueOf(info.name)
                val caps = MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos
                    .first { it.name == name }.getCapabilitiesForType(type.mimeType())
                val color = MediaCodecUtils.selectColorFormat(MediaCodecUtils.DECODER_COLOR_FORMATS, caps)
                    ?: return stock
                val lowLatency = caps.isFeatureSupported(MediaCodecInfo.CodecCapabilities.FEATURE_LowLatency)
                val surfaceSize = java.util.concurrent.atomic.AtomicReference<android.util.Size>()
                val handoff = if (type == VideoCodecMimeType.AV1 && fps >= 90) TextureHandoff(fps) else null
                val factory = MediaCodecWrapperFactory { codecName ->
                    val codec = MediaCodecWrapperFactoryImpl().createByCodecName(codecName)
                    object : MediaCodecWrapper by codec {
                        private var initialSize: android.util.Size? = null
                        private var adaptiveSurface = false

                        override fun dequeueOutputBuffer(info: MediaCodec.BufferInfo, timeoutUs: Long): Int {
                            val index = codec.dequeueOutputBuffer(info, timeoutUs)
                            if (index >= 0) handoff?.awaitPrevious()
                            return index
                        }

                        override fun releaseOutputBuffer(index: Int, render: Boolean) {
                            if (render) handoff?.submitting()
                            codec.releaseOutputBuffer(index, render)
                        }

                        override fun getOutputFormat(): MediaFormat {
                            val output = codec.outputFormat
                            if (!adaptiveSurface) return output
                            // WebRTC receives AV1 without encoded dimensions. Its decoder
                            // aborts on a second format change, even for an adaptive surface.
                            // Keep its texture bounds stable and report actual size below.
                            val size = if (listOf("crop-right","crop-left","crop-bottom","crop-top").all(output::containsKey)) {
                                android.util.Size(output.getInteger("crop-right") - output.getInteger("crop-left") + 1,
                                    output.getInteger("crop-bottom") - output.getInteger("crop-top") + 1)
                            } else android.util.Size(output.getInteger(MediaFormat.KEY_WIDTH), output.getInteger(MediaFormat.KEY_HEIGHT))
                            if (size.width <= 0 || size.height <= 0) return output
                            surfaceSize.set(size)
                            val first = initialSize ?: size.also { initialSize = it }
                            if (size == first) return output
                            return MediaFormat(output).apply {
                                setInteger("crop-left", 0)
                                setInteger("crop-top", 0)
                                setInteger("crop-right", first.width - 1)
                                setInteger("crop-bottom", first.height - 1)
                            }
                        }

                        override fun configure(format: MediaFormat, surface: Surface?, crypto: MediaCrypto?, flags: Int) {
                            // Without a rate hint Android budgets only 30 frames/s on Pixel.
                            format.setInteger(MediaFormat.KEY_PRIORITY, 0)
                            format.setFloat(MediaFormat.KEY_FRAME_RATE, fps.toFloat())
                            format.setFloat(MediaFormat.KEY_OPERATING_RATE, fps.toFloat())
                            if (lowLatency) format.setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
                            adaptiveSurface = surface != null && info.name == "AV1" &&
                                caps.isFeatureSupported(MediaCodecInfo.CodecCapabilities.FEATURE_AdaptivePlayback)
                            codec.configure(format, surface, crypto, flags)
                        }
                    }
                }
                val decoder = AndroidVideoDecoder(factory, name, type, color, context)
                object : VideoDecoder by decoder {
                    override fun initDecode(settings: VideoDecoder.Settings, callback: VideoDecoder.Callback) =
                        decoder.initDecode(settings) { frame, time, qp ->
                            handoff?.onTexture()
                            val size = surfaceSize.get()
                            val texture = frame.buffer as? VideoFrame.TextureBuffer
                            if (size == null || texture == null ||
                                (texture.width == size.width && texture.height == size.height)) {
                                callback.onDecodedFrame(frame, time, qp)
                            } else {
                                val resized = texture.applyTransformMatrix(android.graphics.Matrix(), size.width, size.height)
                                val actual = VideoFrame(resized, frame.rotation, frame.timestampNs)
                                try { callback.onDecodedFrame(actual, time, qp) } finally { actual.release() }
                            }
                        }
                }
            }.getOrDefault(stock)
        }
    })
}
