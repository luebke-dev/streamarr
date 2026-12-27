"""Small, bounded descriptions of playback. No device or network identifiers."""

import re
from typing import Literal

from pydantic import field_validator

from streamarr.shared.schemas import BaseSchema

_VIDEO = frozenset(
    "h264 hevc av1 vp8 vp9 mpeg1video mpeg2video mpeg4 vc1 theora".split()
)
_AUDIO = frozenset(
    "aac ac3 eac3 flac mp3 opus dts alac truehd vorbis pcm mp2 wavpack wma".split()
)
_ALIASES = {
    "avc": "h264",
    "avc1": "h264",
    "h265": "hevc",
    "hvc1": "hevc",
    "hev1": "hevc",
    "av01": "av1",
    "vp09": "vp9",
    "mp4a": "aac",
    "mpeg": "mp3",
    "dca": "dts",
    "wav": "pcm",
}


def _codec(value, known: frozenset[str]) -> str | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    name = value.lower().strip().removeprefix("video/").removeprefix("audio/")
    name = name.replace("h.", "h").replace("-", "").split(".", 1)[0]
    if name.startswith("pcm_"):
        name = "pcm"
    name = _ALIASES.get(name, name)
    return name if name in known else None


class PlaybackSample(BaseSchema):
    """Only these fields may be projected into a playback span."""

    client: Literal["android", "desktop", "browser", "ios", "tv"] | None = None
    display_resolution: str | None = None
    stream_resolution: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    method: (
        Literal["direct_play", "direct_stream", "transcode", "audio", "game", "offline"]
        | None
    ) = None
    connection: Literal["direct", "link", "turn", "offline"] | None = None
    network: Literal["wifi", "ethernet", "cellular"] | None = None

    @field_validator("display_resolution", "stream_resolution", mode="before")
    @classmethod
    def _resolution(cls, value) -> str | None:
        if not isinstance(value, str):
            return None
        match = re.fullmatch(r"([0-9]{1,5})[xX×]([0-9]{1,5})", value)
        if not match:
            return None
        w, h = map(int, match.groups())
        return f"{w}x{h}" if 1 <= min(w, h) <= max(w, h) <= 32768 else None

    @field_validator("video_codec", mode="before")
    @classmethod
    def _video(cls, value) -> str | None:
        return _codec(value, _VIDEO)

    @field_validator("audio_codec", mode="before")
    @classmethod
    def _audio(cls, value) -> str | None:
        return _codec(value, _AUDIO)

    def media_path(self, *, via_link: bool) -> "PlaybackSample":
        # Derive HTTP delivery from the server's existing Link signal. A local
        # download can sync progress over Link while playing entirely on-device.
        if self.method == "offline":
            return self.model_copy(update={"connection": "offline", "network": None})
        return self.model_copy(
            update={
                "method": None if self.method == "game" else self.method,
                "connection": "link" if via_link else "direct",
            }
        )
