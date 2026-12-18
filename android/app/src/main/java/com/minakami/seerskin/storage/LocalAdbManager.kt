package com.minakami.seerskin.storage

import android.content.Context
import android.os.Build
import io.github.muntashirakon.adb.AbsAdbConnectionManager
import org.bouncycastle.asn1.x500.X500Name
import org.bouncycastle.cert.jcajce.JcaX509CertificateConverter
import org.bouncycastle.cert.jcajce.JcaX509v3CertificateBuilder
import org.bouncycastle.operator.jcajce.JcaContentSignerBuilder
import java.io.ByteArrayInputStream
import java.io.File
import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.SecureRandom
import java.security.cert.Certificate
import java.security.cert.CertificateFactory
import java.security.spec.PKCS8EncodedKeySpec
import java.util.Date
import java.util.concurrent.TimeUnit

/**
 * Built-in local ADB client powered by libadb-android (supports Android 11–16 Wireless Debugging
 * TLS+SPAKE2 pairing & autoConnect, as well as direct TCP 127.0.0.1:5555).
 * Users NEVER have to install Shizuku separately!
 */
class LocalAdbManager private constructor(context: Context) : AbsAdbConnectionManager() {

    private val privKey: PrivateKey
    private val cert: Certificate

    init {
        api = Build.VERSION.SDK_INT
        val dir = File(context.filesDir, "adb_keys").apply { mkdirs() }
        val keyFile = File(dir, "adb_priv.pk8")
        val certFile = File(dir, "adb_cert.der")

        if (keyFile.isFile && certFile.isFile) {
            val kf = KeyFactory.getInstance("RSA")
            privKey = kf.generatePrivate(PKCS8EncodedKeySpec(keyFile.readBytes()))
            cert = CertificateFactory.getInstance("X.509")
                .generateCertificate(ByteArrayInputStream(certFile.readBytes()))
        } else {
            val kpg = KeyPairGenerator.getInstance("RSA")
            kpg.initialize(2048, SecureRandom())
            val kp = kpg.generateKeyPair()
            val subject = X500Name("CN=SeerSkinStudio")
            val now = System.currentTimeMillis()
            val notBefore = Date(now - 86400_000L)
            val notAfter = Date(now + 10L * 365 * 86400_000L)
            val builder = JcaX509v3CertificateBuilder(
                subject,
                BigInteger(64, SecureRandom()),
                notBefore,
                notAfter,
                subject,
                kp.public,
            )
            val signer = JcaContentSignerBuilder("SHA256withRSA").build(kp.private)
            val x509 = JcaX509CertificateConverter().getCertificate(builder.build(signer))

            keyFile.writeBytes(kp.private.encoded)
            certFile.writeBytes(x509.encoded)
            privKey = kp.private
            cert = x509
        }
    }

    override fun getPrivateKey(): PrivateKey = privKey
    override fun getCertificate(): Certificate = cert
    override fun getDeviceName(): String = "SeerSkinStudio"

    @Synchronized
    fun execShell(command: String): Pair<Int, String> {
        val marker = "__SEER_RC__"
        val wrapped = "($command); echo $marker\$?"
        android.util.Log.d("SeerSkinAdb", "execShell -> $command")
        val stream = openStream("shell:$wrapped")
        val out = StringBuilder()
        var exitCode = 0
        try {
            stream.use { st ->
                val br = st.openInputStream().bufferedReader(Charsets.UTF_8)
                while (true) {
                    val line = br.readLine() ?: break
                    val idx = line.indexOf(marker)
                    if (idx >= 0) {
                        if (idx > 0) {
                            if (out.isNotEmpty()) out.append('\n')
                            out.append(line.substring(0, idx))
                        }
                        exitCode = line.substring(idx + marker.length).trim().toIntOrNull() ?: 0
                        break
                    }
                    if (out.isNotEmpty()) out.append('\n')
                    out.append(line)
                }
            }
        } catch (e: Throwable) {
            android.util.Log.e("SeerSkinAdb", "execShell error: ${e.message}", e)
            throw e
        }
        return exitCode to out.toString().trimEnd('\r', '\n')
    }

    fun pairWireless(port: Int, pairingCode: String): Boolean {
        return pair("127.0.0.1", port, pairingCode.trim())
    }

    fun connectDirect(port: Int): Boolean {
        return connect("127.0.0.1", port)
    }

    fun autoConnectLocal(context: Context, timeoutSec: Long = 5): Boolean {
        return try {
            autoConnect(context, timeoutSec * 1000L)
        } catch (_: Throwable) {
            false
        }
    }

    companion object {
        @Volatile
        private var instance: LocalAdbManager? = null

        fun getInstance(context: Context): LocalAdbManager =
            instance ?: synchronized(this) {
                instance ?: LocalAdbManager(context.applicationContext).also { instance = it }
            }
    }
}
