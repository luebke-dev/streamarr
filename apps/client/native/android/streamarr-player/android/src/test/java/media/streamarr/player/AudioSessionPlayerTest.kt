package media.streamarr.player

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test

class AudioSessionPlayerTest {
    @Test fun convertsFractionalSecondsAndKeepsBookSpeed() {
        val data = JSONObject().put("position", 12.375).put("duration", 92.5).put("speed", 1.25)
        assertEquals(AudioProgress(92500, 12375, 1.25f), AudioProgress.read(data))
    }

    @Test fun clampsPositionToDurationAndPreservesProgressBeforeDurationArrives() {
        val data = JSONObject().put("position", 34)
        assertEquals(AudioProgress(0, 34000, 1f), AudioProgress.read(data))
        assertEquals(AudioProgress(30000, 30000, 1f), AudioProgress.read(data.put("duration", 30)))
    }

    @Test fun rejectsInvalidRatesAndPositionsBeforePublishingToAndroid() {
        val data = JSONObject().put("position", -1).put("duration", "Infinity").put("speed", "NaN")
        assertEquals(AudioProgress(0, 0, 1f), AudioProgress.read(data))
        assertEquals(1f, AudioProgress.read(data.put("speed", 0)).speed, 0f)
        assertEquals(Long.MAX_VALUE / 1000, AudioProgress.read(data.put("duration", Double.MAX_VALUE)).durationMs)
    }
}
