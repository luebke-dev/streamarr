package media.streamarr.player

import android.app.Activity
import android.hardware.input.InputManager
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import kotlin.math.abs
import kotlin.math.roundToInt

internal enum class RightStick(val x: Int, val y: Int) {
    Z(MotionEvent.AXIS_Z, MotionEvent.AXIS_RZ),
    RX(MotionEvent.AXIS_RX, MotionEvent.AXIS_RY),
    NONE(-1, -1);

    companion object {
        // Select a complete centered pair by capability, never by current deflection.
        fun select(centered: (Int) -> Boolean): RightStick =
            listOf(Z, RX).firstOrNull { centered(it.x) && centered(it.y) } ?: NONE
    }
}

internal class PadState {
    private val keys = BooleanArray(16)
    private var hat = BooleanArray(4)
    private var pressure = intArrayOf(0, 0)
    private var sticks = FloatArray(4)

    fun key(code: Int, down: Boolean): Boolean {
        val index = codes.indexOf(code)
        if (index < 0) return false
        keys[index] = down
        return true
    }

    fun motion(right: RightStick = RightStick.Z, axis: (Int) -> Float) {
        fun stick(id: Int) = if (id < 0) 0f else axis(id).coerceIn(-1f, 1f)
        sticks = floatArrayOf(stick(MotionEvent.AXIS_X), stick(MotionEvent.AXIS_Y), stick(right.x), stick(right.y))
        val x = axis(MotionEvent.AXIS_HAT_X)
        val y = axis(MotionEvent.AXIS_HAT_Y)
        hat = booleanArrayOf(y < -.5f, y > .5f, x < -.5f, x > .5f)
        pressure = listOf(
            maxOf(axis(MotionEvent.AXIS_LTRIGGER), axis(MotionEvent.AXIS_BRAKE)),
            maxOf(axis(MotionEvent.AXIS_RTRIGGER), axis(MotionEvent.AXIS_GAS))
        ).map { (it.coerceIn(0f, 1f) * 255).roundToInt() }.toIntArray()
    }

    fun snapshot(name: String): JSObject {
        val buttons = keys.copyOf()
        for (i in hat.indices) buttons[12+i] = buttons[12+i] || hat[i]
        val triggers = pressure.mapIndexed { i, value ->
            if (value == 0 && keys[6+i]) 255 else value
        }
        for (i in triggers.indices) buttons[6+i] = triggers[i] > 64
        return JSObject().apply {
            put("name", name)
            put("buttons", JSArray(buttons.toList()))
            put("sticks", JSArray(sticks.toList()))
            put("triggers", JSArray(triggers))
        }
    }

    companion object {
        private val codes = intArrayOf(
            KeyEvent.KEYCODE_BUTTON_A, KeyEvent.KEYCODE_BUTTON_B, KeyEvent.KEYCODE_BUTTON_X, KeyEvent.KEYCODE_BUTTON_Y,
            KeyEvent.KEYCODE_BUTTON_L1, KeyEvent.KEYCODE_BUTTON_R1, KeyEvent.KEYCODE_BUTTON_L2, KeyEvent.KEYCODE_BUTTON_R2,
            KeyEvent.KEYCODE_BUTTON_SELECT, KeyEvent.KEYCODE_BUTTON_START, KeyEvent.KEYCODE_BUTTON_THUMBL, KeyEvent.KEYCODE_BUTTON_THUMBR,
            KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN, KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_RIGHT
        )
    }
}

internal class GamePad(activity: Activity, private val emit: (JSObject) -> Unit) : InputManager.InputDeviceListener {
    private val manager = activity.getSystemService(InputManager::class.java)
    private var device: InputDevice? = null
    private var state = PadState()
    private var rightStick: RightStick? = null

    init { manager.registerInputDeviceListener(this, null) }

    fun key(event: KeyEvent): Boolean {
        val pad = event.device ?: return false
        if (!pad.supportsSource(InputDevice.SOURCE_GAMEPAD) && !pad.supportsSource(InputDevice.SOURCE_JOYSTICK)) return false
        if (device != null && device?.id != pad.id) return false
        if (!state.key(event.keyCode, event.action == KeyEvent.ACTION_DOWN)) return false
        device = pad
        if (event.repeatCount == 0) emit(state.snapshot(pad.name))
        return true
    }

    fun motion(event: MotionEvent): Boolean {
        if (!event.isFromSource(InputDevice.SOURCE_JOYSTICK) || event.action != MotionEvent.ACTION_MOVE) return false
        val pad = event.device ?: return false
        if (device != null && device?.id != pad.id) return false
        device = pad
        fun range(axis: Int) = pad.getMotionRange(axis, event.source)
            ?: pad.getMotionRange(axis, InputDevice.SOURCE_JOYSTICK)
        val right = rightStick ?: RightStick.select { id ->
            range(id)?.let { it.min < 0f && it.max > 0f } == true
        }.also { rightStick = it }
        state.motion(right) { axis ->
            val value = event.getAxisValue(axis)
            val flat = range(axis)?.flat ?: 0f
            if (abs(value) <= flat) 0f else value
        }
        emit(state.snapshot(pad.name))
        return true
    }

    @Suppress("DEPRECATION")
    fun rumble(strength: Int, duration: Int) {
        val vibrator = device?.vibrator ?: return
        if (!vibrator.hasVibrator()) return
        val time = duration.coerceIn(0, 5000).toLong()
        if (strength <= 0 || time == 0L) vibrator.cancel()
        else if (android.os.Build.VERSION.SDK_INT >= 26) {
            vibrator.vibrate(android.os.VibrationEffect.createOneShot(time, strength.coerceAtMost(255)))
        } else vibrator.vibrate(time)
    }

    fun reset() {
        rumble(0, 0)
        state = PadState()
        rightStick = null
        if (device != null) emit(JSObject().put("disconnected", true))
        device = null
    }

    fun close() {
        manager.unregisterInputDeviceListener(this)
        reset()
    }

    override fun onInputDeviceRemoved(id: Int) { if (id == device?.id) reset() }
    override fun onInputDeviceChanged(id: Int) { if (id == device?.id) rightStick = null }
    override fun onInputDeviceAdded(id: Int) = Unit
}
