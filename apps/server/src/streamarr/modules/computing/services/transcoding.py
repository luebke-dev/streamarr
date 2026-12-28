"""Per-runner restrictions on negotiated jobs and per-job FFmpeg overrides."""

from pydantic import field_validator

from streamarr.modules.settings.schemas.settings import TranscodingOptions
from streamarr.modules.transcoding.formats import (
    encoder_allowed,
    fits,
    output_dimensions,
)


class HostTranscoding(TranscodingOptions):
    @field_validator("allowed_video_codecs", "allowed_audio_codecs")
    @classmethod
    def nonempty_codecs(cls, value):
        if value == []:
            raise ValueError("Select encoders or clear the host override")
        return value

    def accepts(
        self, codec: str | None, hls: dict | None, source_size: tuple[int, int] | None
    ) -> bool:
        # A codec allow-list restricts encoders, never a stream copied as-is.
        if hls is not None:
            audio = hls.get("audio_codec") or "aac"
            if not encoder_allowed(audio, self.allowed_audio_codecs):
                return False
            codec = hls.get("video_codec") or codec or "h264"
            if hls.get("audio_only"):
                return True
        if not codec or codec == "copy":
            return True
        if not encoder_allowed(codec, self.allowed_video_codecs):
            return False
        if hls is not None and self.max_resolution:
            # With no scaling instruction FFmpeg keeps the source dimensions.
            # An unknown size is only eligible on a host without a size limit.
            target = hls.get("resolution")
            return fits(
                output_dimensions(target) if target else source_size,
                self.max_resolution,
            )
        return True

    def apply(self, payload: dict) -> None:
        # Each candidate gets a new HLS dict. A rejected job must not carry
        # this host's tuning into a retry on another machine.
        key = "optimize" if "optimize" in payload else "hls"
        if key not in payload:
            return
        hls = payload[key].copy()
        if self.thread_count is not None:
            hls["thread_count"] = self.thread_count
        if self.default_crf is not None:
            hls["default_crf"] = self.default_crf
        if key == "hls" and self.hls_segment_duration is not None:
            hls["hls_time"] = self.hls_segment_duration
        if self.ffmpeg_image is not None:
            payload["image"] = self.ffmpeg_image
        payload[key] = hls
