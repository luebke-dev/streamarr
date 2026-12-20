package media.streamarr.player

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.*
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import java.util.UUID

/** Read only the standard Battery Service on a uniquely matching connected pad.
 * Never scan, pair, or disconnect the shared input device. */
@SuppressLint("MissingPermission")
internal class ControllerBattery(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private var active: BluetoothGatt? = null
    var percent: Int? = null
        private set
    val needsAccess get() = Build.VERSION.SDK_INT >= 31 &&
        context.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED

    fun read(name: String) {
        if (needsAccess || active != null) return
        runCatching {
            val manager = context.getSystemService(BluetoothManager::class.java) ?: return
            val pad = manager.getConnectedDevices(BluetoothProfile.GATT)
                .singleOrNull { it.name?.equals(name, ignoreCase = true) == true } ?: return
            val client = pad.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE) ?: return
            active = client
            main.postDelayed({ finish(client) }, 10000)
        }
    }

    private fun finish(client: BluetoothGatt, level: Int? = null) {
        if (active !== client) return
        active = null
        if (level != null && level in 0..100) percent = level
        runCatching { client.close() }
        main.removeCallbacksAndMessages(null)
    }

    fun reset() {
        active?.let { finish(it) }
        percent = null
    }

    private val callback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, state: Int) {
            main.post {
                if (active !== gatt) return@post
                if (status != BluetoothGatt.GATT_SUCCESS || state != BluetoothProfile.STATE_CONNECTED ||
                    !runCatching { gatt.discoverServices() }.getOrDefault(false)) finish(gatt)
            }
        }

        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            main.post {
                if (active !== gatt) return@post
                val level = gatt.getService(UUID.fromString("0000180f-0000-1000-8000-00805f9b34fb"))
                    ?.getCharacteristic(UUID.fromString("00002a19-0000-1000-8000-00805f9b34fb"))
                if (status != BluetoothGatt.GATT_SUCCESS || level == null ||
                    !runCatching { gatt.readCharacteristic(level) }.getOrDefault(false)) finish(gatt)
            }
        }

        @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
        override fun onCharacteristicRead(gatt: BluetoothGatt, c: BluetoothGattCharacteristic, status: Int) {
            complete(gatt, status, c.value)
        }

        override fun onCharacteristicRead(gatt: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray, status: Int) {
            complete(gatt, status, value)
        }

        private fun complete(gatt: BluetoothGatt, status: Int, value: ByteArray?) {
            val level = if (status == BluetoothGatt.GATT_SUCCESS) value?.firstOrNull()?.toInt() else null
            main.post { finish(gatt, level) }
        }
    }
}
