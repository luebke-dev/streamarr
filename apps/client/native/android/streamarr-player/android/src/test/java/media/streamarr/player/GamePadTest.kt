package media.streamarr.player

import android.view.KeyEvent
import android.view.MotionEvent
import org.junit.Assert.*
import org.junit.Test

class GamePadTest {
    @Test fun splitScreenDoesNotStealAConnectedPlayersSlotOrHeldKeys() {
        val slots = PadSlots(2)
        val first = slots.connect(11)!!
        val second = slots.connect(23)!!
        assertSame(first, slots.connect(11))
        assertEquals(1, second.snapshot("Xbox").getInt("player"))
        assertNull(slots.connect(42))
        first.state.key(KeyEvent.KEYCODE_BUTTON_A, true)
        assertFalse(second.snapshot("Xbox").getJSONArray("buttons").getBoolean(0))
        assertEquals(0, slots.remove(11))
        assertEquals(1, slots.current(23)?.index)
        val third = slots.connect(42)!!
        assertEquals(0, third.index)
        assertFalse(third.snapshot("Xbox").getJSONArray("buttons").getBoolean(0))
        assertEquals(42, slots.primary)
        assertEquals(listOf(42, 23), slots.ids())
    }

    @Test fun alternateRightStickDoesNotLeakIntoTriggersOrShoulders() {
        val right = RightStick.select { it == MotionEvent.AXIS_RX || it == MotionEvent.AXIS_RY }
        assertEquals(RightStick.RX, right)
        val state = PadState()
        state.motion(right) { when (it) {
            MotionEvent.AXIS_RX -> .75f
            MotionEvent.AXIS_RY -> -.5f
            MotionEvent.AXIS_Z, MotionEvent.AXIS_RZ -> 1f
            else -> 0f
        } }
        val pad = state.snapshot("Alternate")
        assertEquals(.75, pad.getJSONArray("sticks").getDouble(2), .001)
        assertEquals(-.5, pad.getJSONArray("sticks").getDouble(3), .001)
        for (i in 4..7) assertFalse(pad.getJSONArray("buttons").getBoolean(i))
        for (i in 0..1) assertEquals(0, pad.getJSONArray("triggers").getInt(i))
    }

    @Test fun keepStandardPairAtRestAndNeverMixPartialPairs() {
        val state = PadState()
        val standard = RightStick.select { true }
        state.motion(standard) { if (it == MotionEvent.AXIS_RX) 1f else 0f }
        assertEquals(0.0, state.snapshot("Standard").getJSONArray("sticks").getDouble(2), .001)
        val incomplete = RightStick.select { it == MotionEvent.AXIS_Z || it == MotionEvent.AXIS_RY }
        assertEquals(RightStick.NONE, incomplete)
        state.motion(incomplete) { require(it >= 0); 1f }
        val pad = state.snapshot("Partial")
        for (i in 2..3) assertEquals(0.0, pad.getJSONArray("sticks").getDouble(i), .001)
        assertEquals(255, pad.getJSONArray("triggers").getInt(1))
    }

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
