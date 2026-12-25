from streamarr.modules.music.services.tracks import (
    replay_gain,
    tagged_track,
    track_tags,
)


def test_replaygain_reads_both_container_and_stream_and_skips_malformed_levels():
    probe = {
        "format": {
            "tags": {
                "REPLAYGAIN_TRACK_GAIN": "-6.04 dB ",
                "REPLAYGAIN_ALBUM_GAIN": "2.0 DB",
                "replaygain-track-peak": "1.023",
            }
        },
        "audio_streams": [{"tags": {"replaygain album peak": "0.91"}}],
    }
    assert tagged_track({"title": "Untitled"}, probe)["replay_gain"] == {
        "track_db": -6.04,
        "track_peak": 1.023,
        "album_db": 2.0,
        "album_peak": 0.91,
    }
    for value in ("nan", "inf", "-Infinity", "99999", "-61dB", "32 dB", "bad"):
        assert not replay_gain(
            track_tags({"format": {"tags": {"REPLAYGAIN_TRACK_GAIN": value}}})
        )
    assert replay_gain(
        {"replaygaintrackgain": "-0.1", "replaygaintrackpeak": "-1"}
    ) == {"track_db": -0.1}
