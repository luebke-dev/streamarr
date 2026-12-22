package media.streamarr.player

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONObject

/** One Android Keystore alias per purpose. No plaintext fallback or device backups. */
internal class EncryptedSessionFile(private val channel: String) {
    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return store.getKey(channel, null) as? SecretKey ?: KeyGenerator.getInstance("AES", "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(channel, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes("GCM").setEncryptionPaddings("NoPadding").build())
            generateKey()
        }
    }

    private fun file(c: Context) = File(c.noBackupFilesDir, channel)
    @Synchronized
    fun read(c: Context): JSONObject {
        val bytes = file(c).readBytes()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes, 0, 12))
        return JSONObject(String(cipher.doFinal(bytes, 12, bytes.size - 12)))
    }

    @Synchronized
    fun save(c: Context, data: JSONObject) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val target = file(c)
        val temp = File(target.parentFile, "$channel.new")
        temp.writeBytes(cipher.iv + cipher.doFinal(data.toString().toByteArray()))
        check(temp.renameTo(target))
    }

    @Synchronized
    fun clear(c: Context) {
        val target = file(c)
        check(!target.exists() || target.delete())
    }
}
