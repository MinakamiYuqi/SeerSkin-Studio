package com.minakami.seerskin.storage

import android.content.Context
import android.os.Build
import android.util.Log
import io.github.muntashirakon.adb.AbsAdbConnectionManager
import io.github.muntashirakon.adb.AdbConnection
import io.github.muntashirakon.adb.AdbStream
import org.bouncycastle.asn1.x500.X500Name
import org.bouncycastle.cert.jcajce.JcaX509CertificateConverter
import org.bouncycastle.cert.jcajce.JcaX509v3CertificateBuilder
import org.bouncycastle.operator.jcajce.JcaContentSignerBuilder
import java.io.BufferedReader
import java.io.ByteArrayInputStream
import java.io.File
import java.io.IOException
import java.io.InputStreamReader
import java.io.OutputStream
import java.math.BigInteger
import java.net.ConnectException
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.SecureRandom
import java.security.cert.Certificate
import java.security.cert.CertificateFactory
import java.security.spec.PKCS8EncodedKeySpec
import java.util.Date
import java.util.UUID
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * Built-in local ADB client powered by libadb-android (supports Android 11–16 Wireless Debugging
 * TLS+SPAKE2 pairing & autoConnect, as well as direct TCP 127.0.0.1:5555).
 *
 * Uses a SINGLE persistent interactive `shell:` stream with unique nonce-delimited framing,
 * strict watchdog timeouts, and automatic reconnect on timeout/EOF to prevent libadb-android
 * per-command stream open/close deadlocks.
 */
class LocalAdbManager private constructor(context: Context) : AbsAdbConnectionManager() {

    private val appContext: Context = context.applicationContext
    private val privKeyPkcs8: ByteArray
    private val cert: Certificate

    @Volatile
    private var lastPort: Int = -1

    private var shellStream: AdbStream? = null
    private var shellReader: BufferedReader? = null
    private var shellOut: OutputStream? = null
    @Volatile
    private var execPipeSupported: Boolean = true
    @Volatile
    private var execStage: String = "open_exec"
    @Volatile
    private var lastReadSnippet: String = ""

    @Volatile
    private var ioExec: ExecutorService = newIoExecutor()

    private val wakeupScheduler: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "SeerSkinAdbWake").apply { isDaemon = true }
    }

    // Cached reflection fields for rescuing libadb-android 3.1.1 AdbConnection.open() lost-wakeup deadlock
    private val openedStreamsField = try {
        AdbConnection::class.java.getDeclaredField("mOpenedStreams").apply { isAccessible = true }
    } catch (_: Throwable) {
        null
    }
    private val streamRemoteIdField = try {
        AdbStream::class.java.getDeclaredField("mRemoteId").apply { isAccessible = true }
    } catch (_: Throwable) {
        null
    }
    private val streamClosedField = try {
        AdbStream::class.java.getDeclaredField("mIsClosed").apply { isAccessible = true }
    } catch (_: Throwable) {
        null
    }

    private fun newIoExecutor(): ExecutorService = Executors.newSingleThreadExecutor { r ->
        Thread(r, "SeerSkinAdbIO").apply { isDaemon = true }
    }

    private fun resetIoExecutor() {
        val old = ioExec
        ioExec = newIoExecutor()
        try {
            old.shutdownNow()
        } catch (_: Throwable) {
        }
    }

    init {
        api = Build.VERSION.SDK_INT
        setTimeout(10, TimeUnit.SECONDS)
        val dir = File(appContext.filesDir, "adb_keys").apply { mkdirs() }
        val keyFile = File(dir, "adb_priv.pk8")
        val certFile = File(dir, "adb_cert.der")

        if (keyFile.isFile && certFile.isFile) {
            privKeyPkcs8 = keyFile.readBytes()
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

            val pkcs8 = kp.private.encoded
            keyFile.writeBytes(pkcs8)
            certFile.writeBytes(x509.encoded)
            privKeyPkcs8 = pkcs8
            cert = x509
        }
    }

    // Return a fresh PrivateKey instance each time so AdbConnection.close()->mKeyPair.destroy()
    // cannot corrupt our stored key across reconnects.
    override fun getPrivateKey(): PrivateKey =
        KeyFactory.getInstance("RSA").generatePrivate(PKCS8EncodedKeySpec(privKeyPkcs8))
    override fun getCertificate(): Certificate = cert
    override fun getDeviceName(): String = "SeerSkinStudio"

    /**
     * Rescue libadb-android 3.1.1 lost-wakeup bug in AdbConnection.open(String):
     * it calls stream.wait() without checking mRemoteId != 0 first. On fast loopback
     * (127.0.0.1), adbd can return A_OKAY before open() enters wait(), hanging forever.
     */
    private fun openStreamSafe(destination: String): AdbStream {
        // Capture conn BEFORE entering openStream(), because getAdbConnection() and openStream()
        // share the same mLock in AbsAdbConnectionManager! Reading mOpenedStreams directly avoids deadlock.
        val conn = adbConnection ?: throw IOException("ADB 未连接")
        val fMap = openedStreamsField
        val fRem = streamRemoteIdField
        val fCls = streamClosedField
        val rescueTask = if (fMap != null && fRem != null && fCls != null) {
            wakeupScheduler.scheduleWithFixedDelay({
                try {
                    @Suppress("UNCHECKED_CAST")
                    val map = fMap.get(conn) as? Map<*, *> ?: return@scheduleWithFixedDelay
                    for (v in map.values) {
                        val st = v as? AdbStream ?: continue
                        val remId = try { fRem.getInt(st) } catch (_: Throwable) { 0 }
                        val closed = try { fCls.getBoolean(st) } catch (_: Throwable) { false }
                        if (remId != 0 || closed) {
                            synchronized(st) {
                                (st as Object).notifyAll()
                            }
                            Log.i("SeerSkinAdb", "rescued lost wakeup on AdbStream (remoteId=$remId closed=$closed)")
                        }
                    }
                } catch (_: Throwable) {
                }
            }, 25L, 25L, TimeUnit.MILLISECONDS)
        } else {
            null
        }
        return try {
            openStream(destination)
        } finally {
            try {
                rescueTask?.cancel(false)
            } catch (_: Throwable) {
            }
        }
    }

    private fun closePersistentShell() {
        val st = shellStream
        shellStream = null
        shellReader = null
        shellOut = null
        try {
            st?.close()
        } catch (_: Throwable) {
        }
    }

    private fun safeDisconnect() {
        closePersistentShell()
        try {
            super.disconnect()
        } catch (_: Throwable) {
        }
    }

    /**
     * Opens a raw PTY-free `exec:sh` pipe (Android 5.0+ adbd built-in):
     * no /dev/pts allocation, no mkshrc, no stty/TCSAFLUSH input swallowing, no CR/LF mangling.
     */
    private fun ensurePersistentShell() {
        if (!isConnected) {
            closePersistentShell()
            throw IOException("ADB 通道未建立或已断开")
        }
        val cur = shellStream
        if (cur != null && !cur.isClosed && shellReader != null && shellOut != null) {
            return
        }
        closePersistentShell()
        val st = openStreamSafe("exec:sh")
        val reader = BufferedReader(InputStreamReader(st.openInputStream(), Charsets.UTF_8))
        val out = st.openOutputStream()
        shellStream = st
        shellReader = reader
        shellOut = out
        Log.i("SeerSkinAdb", "persistent exec:sh pipe opened")
    }

    /**
     * Fallback non-interactive one-shot `shell:<cmd>` service (no stdin writes, reads until EOF).
     */
    private fun execOneShotViaShellService(command: String): Pair<Int, String> {
        if (!isConnected) throw IOException("ADB 通道未建立或已断开")
        val remoteCmd = "shell:( $command ) 2>&1; _ss_rc=\$?; echo ''; echo '__SS_RC__:'\$_ss_rc"
        execStage = "oneshot_open"
        val st = openStreamSafe(remoteCmd)
        try {
            execStage = "oneshot_read"
            val reader = BufferedReader(InputStreamReader(st.openInputStream(), Charsets.UTF_8))
            val sb = StringBuilder()
            var exitCode = 0
            while (true) {
                val rawLine = try {
                    reader.readLine()
                } catch (e: IOException) {
                    if (e.message?.contains("closed", ignoreCase = true) == true) null else throw e
                } ?: break
                val clean = rawLine.trimEnd('\r')
                if (clean.isNotBlank()) lastReadSnippet = clean.take(60)
                if (clean.startsWith("__SS_RC__:")) {
                    exitCode = clean.removePrefix("__SS_RC__:").trim().toIntOrNull() ?: 0
                    continue
                }
                if (sb.isNotEmpty()) sb.append('\n')
                sb.append(clean)
            }
            return exitCode to sb.toString().trimEnd('\r', '\n')
        } finally {
            try {
                st.close()
            } catch (_: Throwable) {
            }
        }
    }

    private fun reconnectOnce(): Boolean {
        return try {
            safeDisconnect()
            val ok = when {
                lastPort > 0 -> connectDirect(lastPort) || autoConnectLocal(appContext, 3)
                else -> connectDirect(5555) || autoConnectLocal(appContext, 4)
            }
            Log.i("SeerSkinAdb", "reconnectOnce result=$ok (lastPort=$lastPort)")
            ok
        } catch (e: Throwable) {
            Log.w("SeerSkinAdb", "reconnectOnce error: ${e.message}")
            safeDisconnect()
            false
        }
    }

    @Synchronized
    fun execShell(command: String, timeoutMs: Long = 20_000L): Pair<Int, String> {
        var firstErr: Throwable? = null
        var lastErr: Throwable? = null
        var firstStage = "open_exec"
        var firstSnippet = ""

        for (attempt in 0..1) {
            val useOneShot = (attempt == 1) || !execPipeSupported
            val nonce = UUID.randomUUID().toString().replace("-", "").take(12)
            val startMark = "__SS_B_${nonce}__"
            val endPrefix = "__SS_E_${nonce}:"
            val payload = "echo \"__SS_B_\"\"${nonce}__\"; ( $command ) 2>&1; _ss_rc=\$?; echo ''; echo \"__SS_E_\"\"${nonce}:\$_ss_rc\"\n"
            val effTimeout = if (attempt == 0) minOf(timeoutMs, 8_000L) else timeoutMs
            execStage = if (useOneShot) "oneshot_open" else "open_exec"
            lastReadSnippet = ""

            val future = ioExec.submit<Pair<Int, String>> {
                if (useOneShot) {
                    return@submit execOneShotViaShellService(command)
                }
                execStage = "open_exec"
                try {
                    ensurePersistentShell()
                } catch (ce: ConnectException) {
                    execPipeSupported = false
                    Log.w("SeerSkinAdb", "exec:sh rejected, switching to one-shot shell: ${ce.message}")
                    return@submit execOneShotViaShellService(command)
                }
                val outStream = shellOut ?: throw IOException("ADB exec output unavailable")
                val reader = shellReader ?: throw IOException("ADB exec reader unavailable")
                execStage = "write_cmd"
                outStream.write(payload.toByteArray(Charsets.UTF_8))
                outStream.flush()
                execStage = "read_out"

                val sb = StringBuilder()
                var capturing = false
                var exitCode = 0
                while (true) {
                    val rawLine = reader.readLine() ?: throw IOException("ADB exec EOF")
                    val clean = rawLine.trimEnd('\r')
                    if (clean.isNotBlank()) lastReadSnippet = clean.take(60)
                    if (!capturing) {
                        if (clean == startMark || clean.endsWith(startMark)) {
                            capturing = true
                        }
                        continue
                    }
                    if (clean.startsWith(endPrefix)) {
                        exitCode = clean.removePrefix(endPrefix).trim().toIntOrNull() ?: 0
                        break
                    }
                    val idx = clean.indexOf(endPrefix)
                    if (idx >= 0) {
                        if (idx > 0) {
                            if (sb.isNotEmpty()) sb.append('\n')
                            sb.append(clean.substring(0, idx))
                        }
                        exitCode = clean.substring(idx + endPrefix.length).trim().toIntOrNull() ?: 0
                        break
                    }
                    if (sb.isNotEmpty()) sb.append('\n')
                    sb.append(clean)
                }
                exitCode to sb.toString().trimEnd('\r', '\n')
            }

            try {
                return future.get(effTimeout, TimeUnit.MILLISECONDS)
            } catch (e: TimeoutException) {
                if (firstErr == null) {
                    firstErr = e
                    firstStage = execStage
                    firstSnippet = lastReadSnippet
                }
                lastErr = e
                Log.w("SeerSkinAdb", "execShell attempt=$attempt timeout (${effTimeout}ms, stage=$execStage, snippet=$lastReadSnippet): $command")
                future.cancel(true)
                closePersistentShell()
                resetIoExecutor()
            } catch (e: Throwable) {
                if (firstErr == null) {
                    firstErr = e
                    firstStage = execStage
                    firstSnippet = lastReadSnippet
                }
                lastErr = e
                Log.w("SeerSkinAdb", "execShell attempt=$attempt failed (stage=$execStage): ${e.message ?: e.javaClass.simpleName}")
                future.cancel(true)
                closePersistentShell()
            }

            if (attempt == 0 && !isConnected) {
                if (!reconnectOnce()) break
            }
        }
        val errObj = firstErr ?: lastErr
        val snippetPart = if (firstSnippet.isNotBlank()) ", 输出:$firstSnippet" else ""
        val errText = when (errObj) {
            is TimeoutException -> "命令响应超时 (${minOf(timeoutMs, 8_000L)}ms, 阶段:$firstStage$snippetPart)"
            null -> "unknown"
            else -> (errObj.message?.takeIf { it.isNotBlank() } ?: errObj.javaClass.simpleName) + snippetPart
        }
        val msg = if (lastPort > 0) {
            "无线调试连接已断开（端口 $lastPort 可能已刷新，请查看系统「无线调试」主界面最新端口填入「无线调试连接端口」后点「直接/自动连接」；原因：$errText）"
        } else {
            "ADB 通信超时或断开（$errText），请在「权限设置」重新连接"
        }
        throw IllegalStateException(msg)
    }

    @Synchronized
    override fun disconnect() {
        safeDisconnect()
    }

    private val prefs by lazy {
        appContext.getSharedPreferences("seerskin_prefs", Context.MODE_PRIVATE)
    }

    fun hasPairedRecord(): Boolean = prefs.getBoolean("wireless_adb_paired", false)

    fun markPairedRecord() {
        prefs.edit().putBoolean("wireless_adb_paired", true).apply()
    }

    fun pairWireless(port: Int, pairingCode: String): Boolean {
        val ok = pair("127.0.0.1", port, pairingCode.trim())
        if (ok) markPairedRecord()
        return ok
    }

    @Synchronized
    fun connectDirect(port: Int): Boolean {
        safeDisconnect()
        return try {
            val ok = connect("127.0.0.1", port)
            if (ok) {
                lastPort = port
                if (port != 5555) markPairedRecord()
            } else {
                safeDisconnect()
            }
            ok
        } catch (e: Throwable) {
            Log.w("SeerSkinAdb", "connectDirect($port) failed: ${e.message}")
            safeDisconnect()
            false
        }
    }

    @Synchronized
    fun autoConnectLocal(context: Context, timeoutSec: Long = 5): Boolean {
        safeDisconnect()
        return try {
            val ok = autoConnect(context, timeoutSec * 1000L)
            if (ok) {
                lastPort = -1
                markPairedRecord()
            } else {
                safeDisconnect()
            }
            ok
        } catch (_: Throwable) {
            safeDisconnect()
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
