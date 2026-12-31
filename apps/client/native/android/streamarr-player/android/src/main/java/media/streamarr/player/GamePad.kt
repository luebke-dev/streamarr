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

/** Device removals free a slot without renumbering the other players. */
internal class PadSlots(count: Int) {
    internal class Slot(val index: Int, val id: Int) {
        val state = PadState()
        var rightStick: RightStick? = null

        fun snapshot(name: String): JSObject = state.snapshot(name).apply {
            put("player", index)
        }
    }

    private val slots = arrayOfNulls<Slot>(count.coerceIn(1, 4))
    val primary get() = slots[0]?.id
    fun current(id: Int) = slots.firstOrNull { it?.id == id }
    fun connect(id: Int): Slot? {
        current(id)?.let { return it }
        val index = slots.indexOf(null)
        if (index < 0) return null
        return Slot(index, id).also { slots[index] = it }
    }

    fun remove(id: Int): Int? {
        val slot = current(id) ?: return null
        slots[slot.index] = null
        return slot.index
    }

    fun ids() = slots.mapNotNull { it?.id }
}

internal class GamePad(
    private val activity: Activity,
    count: Int,
    private val emit: (JSObject) -> Unit
) : InputManager.InputDeviceListener {
    private val manager = activity.getSystemService(InputManager::class.java)
    private val slots = PadSlots(count)
    private val device get() = slots.primary?.let { manager.getInputDevice(it) }
    private var active = true

    init {
        manager.registerInputDeviceListener(this, null)
        discover()
    }

    private fun discover() {
        if (!active) return
        for (id in manager.inputDeviceIds) {
            if (slots.current(id) != null) continue
            val pad = manager.getInputDevice(id) ?: continue
            if (pad.isVirtual || !pad.supportsSource(InputDevice.SOURCE_GAMEPAD)) continue
            if (!pad.supportsSource(InputDevice.SOURCE_JOYSTICK) && !pad.hasKeys(KeyEvent.KEYCODE_BUTTON_A).first()) continue
            val slot = slots.connect(id) ?: break
            emit(slot.snapshot(pad.name))
        }
    }

    private val bluetooth = ControllerBattery(activity.applicationContext)
    @Suppress("DEPRECATION")
    private val phoneMotor = if (android.os.Build.VERSION.SDK_INT >= 31) {
        activity.getSystemService(android.os.VibratorManager::class.java)?.defaultVibrator
    } else activity.getSystemService(android.os.Vibrator::class.java)
    private var runningMotor: android.os.Vibrator? = null
    private val phone = activity.getSystemService(android.os.BatteryManager::class.java)
    private val power = activity.getSystemService(android.os.PowerManager::class.java)
    private val network = activity.getSystemService(android.net.ConnectivityManager::class.java)
    private var phoneAt = -15000L
    private var phoneLevel: Int? = null
    fun batteries(): JSObject {
        val now = android.os.SystemClock.elapsedRealtime()
        if (now - phoneAt >= 15000) {
            phoneAt = now
            phoneLevel = phone.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY)
                .takeIf { it in 0..100 }
        }
        val charge = phone.getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER)
            .takeIf { it > 0 }
        // Charging can pause at a battery protection threshold while still plugged in.
        val plugged = phone.isCharging || runCatching {
            val filter = android.content.IntentFilter(android.content.Intent.ACTION_BATTERY_CHANGED)
            (activity.registerReceiver(null, filter)
                ?.getIntExtra(android.os.BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0
        }.getOrDefault(false)
        val controller = batteryPercent()
        val caps = runCatching { network.getNetworkCapabilities(network.activeNetwork) }.getOrNull()
        val transport = caps.streamTransport()
        val thermal = if (android.os.Build.VERSION.SDK_INT >= 29) power.currentThermalStatus else 0
        return JSObject().put("powerSave", power.isPowerSaveMode)
            .put("warm", thermal >= android.os.PowerManager.THERMAL_STATUS_MODERATE)
            .put("hot", thermal >= android.os.PowerManager.THERMAL_STATUS_SEVERE)
            .put("downstreamKbps", caps?.linkDownstreamBandwidthKbps?.takeIf { it > 0 })
            .put("frequency", if (transport == "wifi") wifiFrequency(activity, caps) else null)
            .put("chargeUah", charge)
            .put("network", transport).put("cellular", transport == "cellular").put("phone", phoneLevel).put("charging", plugged).put("battery",controller)
            .put("needsAccess", device != null && controller == null && bluetooth.needsAccess)
    }

    private var batteryAt = -60000L
    private var battery: Int? = null
    private fun batteryPercent(): Int? {
        val pad = device ?: return null
        val now = android.os.SystemClock.elapsedRealtime()
        if (now - batteryAt >= 60000) {
            batteryAt = now
            battery = if (android.os.Build.VERSION.SDK_INT < 31) null else runCatching {
                val state = pad.batteryState
                if (state.isPresent && state.capacity in 0f..1f) (100 * state.capacity).roundToInt() else null
            }.getOrNull()
            if (battery == null) bluetooth.read(pad.name)
        }
        return battery ?: bluetooth.percent
    }

    fun resume() {
        active = true
        discover()
    }

    fun pause() {
        active = false
        reset()
    }

    fun key(event: KeyEvent): Boolean {
        val pad = event.device ?: return false
        if (!event.isFromSource(InputDevice.SOURCE_GAMEPAD) &&
            !pad.supportsSource(InputDevice.SOURCE_GAMEPAD) &&
            !pad.supportsSource(InputDevice.SOURCE_JOYSTICK)) return false
        if (!active) return false
        val slot = slots.connect(pad.id) ?: return false
        if (event.keyCode == KeyEvent.KEYCODE_BUTTON_MODE) {
            if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0)
                emit(JSObject().put("guide", true))
            return true
        }
        if (!slot.state.key(event.keyCode, event.action == KeyEvent.ACTION_DOWN)) return false
        if (event.repeatCount == 0) emit(slot.snapshot(pad.name).put("eventTime", event.eventTime))
        return true
    }

    fun motion(event: MotionEvent): Boolean {
        if (!event.isFromSource(InputDevice.SOURCE_JOYSTICK) || event.action != MotionEvent.ACTION_MOVE) return false
        val pad = event.device ?: return false
        if (!active) return false
        val slot = slots.connect(pad.id) ?: return false
        fun range(axis: Int) = pad.getMotionRange(axis, event.source)
            ?: pad.getMotionRange(axis, InputDevice.SOURCE_JOYSTICK)
        val right = slot.rightStick ?: RightStick.select { id ->
            range(id)?.let { it.min < 0f && it.max > 0f } == true
        }.also { slot.rightStick = it }
        slot.state.motion(right) { axis ->
            val value = event.getAxisValue(axis)
            val flat = range(axis)?.flat ?: 0f
            if (abs(value) <= flat) 0f else value
        }
        emit(slot.snapshot(pad.name).put("eventTime", event.eventTime))
        return true
    }

    @Suppress("DEPRECATION")
    fun rumble(strength: Int, duration: Int, onPhone: Boolean = false) {
        val time = duration.coerceIn(0, 5000).toLong()
        if (!active || strength <= 0 || time == 0L) {
            runningMotor?.cancel()
            runningMotor = null
            return
        }
        val vibrator = if (onPhone) {
            if (device != null) return
            phoneMotor ?: return
        } else device?.vibrator ?: return
        if (!vibrator.hasVibrator()) return
        if (vibrator !== runningMotor) runningMotor?.cancel()
        runningMotor = vibrator
        if (android.os.Build.VERSION.SDK_INT >= 26) {
            vibrator.vibrate(android.os.VibrationEffect.createOneShot(time, strength.coerceAtMost(255)))
        } else vibrator.vibrate(time)
    }

    private fun disconnect(id: Int) {
        val index = slots.remove(id) ?: return
        emit(JSObject().put("disconnected", true).put("player", index))
        if (index == 0) {
            rumble(0, 0)
            bluetooth.reset()
            batteryAt = -60000L
        }
    }

    private fun reset() {
        rumble(0, 0)
        slots.ids().forEach { disconnect(it) }
    }

    fun close() {
        manager.unregisterInputDeviceListener(this)
        pause()
    }

    override fun onInputDeviceRemoved(id: Int) {
        disconnect(id)
        discover()
    }
    override fun onInputDeviceChanged(id: Int) {
        slots.current(id)?.rightStick = null
        discover()
    }
    override fun onInputDeviceAdded(id: Int) = discover()
}

internal fun android.net.NetworkCapabilities?.streamTransport(): String? = when {
    this == null -> null
    hasTransport(android.net.NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
    hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
    hasTransport(android.net.NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
    else -> null
}

@Suppress("DEPRECATION")
internal fun wifiFrequency(context: android.content.Context, caps: android.net.NetworkCapabilities?): Int? = runCatching {
    val info = if (android.os.Build.VERSION.SDK_INT >= 31) caps?.transportInfo as? android.net.wifi.WifiInfo
        else context.applicationContext.getSystemService(android.net.wifi.WifiManager::class.java)?.connectionInfo
    info?.frequency?.takeIf { it > 0 }
}.getOrNull()
