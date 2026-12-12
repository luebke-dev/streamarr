package media.streamarr.player

import android.view.KeyEvent
import android.view.MotionEvent
import org.junit.Assert.*
import org.junit.Test

class GamePadTest {
    @Test fun rightStickCannotPressShoulderOrTrigger() {
        val state = PadState()
        state.motion { when (it) {
            MotionEvent.AXIS_Z -> -1f
            MotionEvent.AXIS_RZ -> 1f
            else -> 0f
        } }
        val pad = state.snapshot("Xbox")
        assertEquals(-1.0, pad.getJSONArray("sticks").getDouble(2), 0.001)
        assertEquals(1.0, pad.getJSONArray("sticks").getDouble(3), 0.001)
        assertFalse(pad.getJSONArray("buttons").getBoolean(5))
        assertFalse(pad.getJSONArray("buttons").getBoolean(7))
        assertEquals(0, pad.getJSONArray("triggers").getInt(1))
    }

    @Test fun independentTriggerPressureAndShoulderKeys() {
        val state = PadState()
        assertTrue(state.key(KeyEvent.KEYCODE_BUTTON_R1, true))
        state.motion { if (it == MotionEvent.AXIS_GAS) .5f else 0f }
        val pad = state.snapshot("Xbox")
        assertEquals(128, pad.getJSONArray("triggers").getInt(1))
        assertTrue(pad.getJSONArray("buttons").getBoolean(5))
        assertTrue(pad.getJSONArray("buttons").getBoolean(7))
        state.motion { 0f }
        val buttons = state.snapshot("Xbox").getJSONArray("buttons")
        assertFalse(buttons.getBoolean(7))
        assertTrue(buttons.getBoolean(5))
    }

    @Test fun dpadAndHatCanCoexistAndBackIsNotIntercepted() {
        val state = PadState()
        assertFalse(state.key(KeyEvent.KEYCODE_BACK, true))
        state.key(KeyEvent.KEYCODE_DPAD_LEFT, true)
        state.motion { if (it == MotionEvent.AXIS_HAT_Y) -1f else 0f }
        val buttons = state.snapshot("Xbox").getJSONArray("buttons")
        assertTrue(buttons.getBoolean(12))
        assertTrue(buttons.getBoolean(14))
        state.motion { 0f }
        assertFalse(state.snapshot("Xbox").getJSONArray("buttons").getBoolean(12))
    }
}
