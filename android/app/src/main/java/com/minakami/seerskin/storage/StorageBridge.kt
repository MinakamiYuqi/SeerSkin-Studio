package com.minakami.seerskin.storage

import android.content.ComponentName
import android.content.Context
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.os.IBinder
import com.minakami.seerskin.BuildConfig
import rikka.shizuku.Shizuku
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Unified 4-channel Android storage bridge for reading & writing
 * `/sdcard/Android/data/com.taomee.seer.mobile/files/yoo`:
 *
 *  1. Direct file access (Android <= 10 or unrestricted ROMs)
 *  2. Root (`su`)
 *  3. Shizuku UserService (optional zero-config for existing Shizuku users)
 *  4. Built-in Local Wireless ADB (no Shizuku required!)
 *
 * Uses our app's own external cache dir (`/sdcard/Android/data/com.minakami.seerskin/cache/xfer`)
 * as a zero-overhead binary staging area shared natively between the App and UID 2000/0!
 */
class StorageBridge(private val context: Context) {

    enum class Mode(val label: String) {
        NONE("未授权（请开启无线调试 / Shizuku / Root）"),
        DIRECT("直接访问（Android 10 及以下）"),
        ROOT("Root (su)"),
        SHIZUKU("Shizuku 授权"),
        LOCAL_ADB("内置无线调试 ADB（免装 Shizuku）"),
    }

    companion object {
        const val GAME_PKG = "com.taomee.seer.mobile"
        const val YOO_ROOT = "/sdcard/Android/data/$GAME_PKG/files/yoo"
        private const val SHIZUKU_REQ_CODE = 10086
    }

    @Volatile
    var mode: Mode = Mode.NONE
        private set

    @Volatile
    private var shizukuService: IShellBridge? = null

    private val xferDir: File by lazy {
        val ext = context.externalCacheDir ?: context.cacheDir
        File(ext, "xfer").apply { mkdirs() }
    }

    private val shizukuUserServiceArgs by lazy {
        Shizuku.UserServiceArgs(ComponentName(context.packageName, ShizukuShellService::class.java.name))
            .daemon(false)
            .processNameSuffix("shell_bridge")
            .debuggable(BuildConfig.DEBUG)
            .version(BuildConfig.VERSION_CODE)
    }

    private fun shellQuote(s: String): String = "'" + s.replace("'", "'\\''") + "'"

    /**
     * Auto-probe available channels in priority order without popping unexpected dialogs.
     */
    fun autoDetect(): Mode {
        // 1. Direct check
        val directTest = File("$YOO_ROOT/PetAnimPackage/ManifestFiles")
        if (directTest.isDirectory && directTest.canRead() && directTest.canWrite()) {
            mode = Mode.DIRECT
            return mode
        }

        // 2. Root check
        if (testRoot()) {
            mode = Mode.ROOT
            return mode
        }

        // 3. Shizuku check (if already granted)
        if (isShizukuReady() && bindShizukuBlocking()) {
            mode = Mode.SHIZUKU
            return mode
        }

        // 4. Built-in Local ADB (true liveness check + saved port + mDNS + 5555 fallback)
        val adb = LocalAdbManager.getInstance(context)
        if (adb.isActuallyAlive(2_000L)) {
            mode = Mode.LOCAL_ADB
            return mode
        }
        // Fast reconnect via persisted lastPort / mDNS / 5555
        if (adb.autoConnectWithSavedPort(context, 4)) {
            mode = Mode.LOCAL_ADB
            return mode
        }

        mode = Mode.NONE
        return mode
    }

    fun isShizukuInstalledAndAlive(): Boolean = try {
        Shizuku.pingBinder()
    } catch (_: Throwable) {
        false
    }

    fun isShizukuReady(): Boolean = try {
        Shizuku.pingBinder() && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
    } catch (_: Throwable) {
        false
    }

    fun requestShizukuPermission(): Boolean {
        if (!isShizukuInstalledAndAlive()) return false
        if (isShizukuReady()) {
            if (bindShizukuBlocking()) {
                mode = Mode.SHIZUKU
                return true
            }
            return false
        }
        Shizuku.requestPermission(SHIZUKU_REQ_CODE)
        return false
    }

    fun bindShizukuBlocking(): Boolean {
        if (shizukuService != null) return true
        if (!isShizukuReady()) return false
        val latch = CountDownLatch(1)
        val conn = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
                shizukuService = IShellBridge.Stub.asInterface(service)
                latch.countDown()
            }

            override fun onServiceDisconnected(name: ComponentName?) {
                shizukuService = null
            }
        }
        return try {
            Shizuku.bindUserService(shizukuUserServiceArgs, conn)
            latch.await(4, TimeUnit.SECONDS)
            shizukuService != null
        } catch (_: Throwable) {
            false
        }
    }

    fun pairAndConnectWirelessAdb(pairPort: Int, pairingCode: String, connectPort: Int? = null): String {
        val adb = LocalAdbManager.getInstance(context)
        val paired = adb.pairWireless(pairPort, pairingCode)
        if (!paired) {
            throw IllegalStateException("无线调试配对失败，请检查配对端口和 6 位配对码是否正确")
        }
        val connected = if (connectPort != null && connectPort > 0) {
            adb.connectDirect(connectPort)
        } else {
            adb.autoConnectLocal(context, 6)
        }
        if (!connected) {
            throw IllegalStateException("配对已成功！但自动连接无线调试端口超时，请填写无线调试主界面的端口后点「直接连接」")
        }
        mode = Mode.LOCAL_ADB
        return "无线调试配对并连接成功！"
    }

    fun connectLocalAdbPort(port: Int): Boolean {
        val adb = LocalAdbManager.getInstance(context)
        val ok = adb.connectDirect(port)
        if (ok) mode = Mode.LOCAL_ADB
        return ok
    }

    fun autoConnectWirelessAdb(): Boolean {
        val adb = LocalAdbManager.getInstance(context)
        val ok = adb.autoConnectWithSavedPort(context, 5)
        if (ok) mode = Mode.LOCAL_ADB
        return ok
    }

    /**
     * Lightweight foreground resume check: if we were using Local ADB (or have a paired record),
     * verify true liveness and silently heal a dropped socket without blocking the UI.
     */
    fun ensureLocalAdbAliveOrReconnect(): Boolean {
        if (mode == Mode.DIRECT || mode == Mode.ROOT || mode == Mode.SHIZUKU) return true
        val adb = LocalAdbManager.getInstance(context)
        if (mode != Mode.LOCAL_ADB && !adb.hasPairedRecord()) return false
        if (adb.isActuallyAlive(2_000L)) {
            mode = Mode.LOCAL_ADB
            return true
        }
        val ok = adb.autoConnectWithSavedPort(context, 3)
        mode = if (ok) Mode.LOCAL_ADB else Mode.NONE
        return ok
    }

    private fun testRoot(): Boolean = try {
        val (rc, out) = execViaSu("id")
        rc == 0 && out.contains("uid=0")
    } catch (_: Throwable) {
        false
    }

    private fun execViaSu(cmd: String): Pair<Int, String> {
        val proc = ProcessBuilder("su", "-c", cmd).redirectErrorStream(true).start()
        val sb = StringBuilder()
        val finished = proc.waitFor(3, TimeUnit.SECONDS)
        if (!finished) {
            proc.destroyForcibly()
            return -1 to "su timeout"
        }
        BufferedReader(InputStreamReader(proc.inputStream)).use { br ->
            var line: String?
            while (br.readLine().also { line = it } != null) {
                if (sb.isNotEmpty()) sb.append('\n')
                sb.append(line)
            }
        }
        return proc.exitValue() to sb.toString()
    }

    fun exec(cmd: String): Pair<Int, String> = when (mode) {
        Mode.ROOT -> execViaSu(cmd)
        Mode.SHIZUKU -> {
            val svc = shizukuService ?: run {
                bindShizukuBlocking()
                shizukuService
            } ?: throw IllegalStateException("Shizuku 服务未连接")
            val raw = svc.exec(cmd)
            val nl = raw.indexOf('\n')
            if (nl < 0) (raw.toIntOrNull() ?: 0) to ""
            else (raw.substring(0, nl).toIntOrNull() ?: 0) to raw.substring(nl + 1)
        }
        Mode.LOCAL_ADB -> LocalAdbManager.getInstance(context).execShell(cmd)
        Mode.DIRECT -> {
            val proc = ProcessBuilder("sh", "-c", cmd).redirectErrorStream(true).start()
            val out = proc.inputStream.bufferedReader().readText()
            proc.waitFor() to out.trimEnd()
        }
        Mode.NONE -> throw IllegalStateException("尚未获得 Android/data 访问权限，请先在「权限与设置」完成无线调试或 Shizuku 授权")
    }

    fun isGameInstalledAndValid(): Boolean {
        if (mode == Mode.NONE) return false
        return exists("$YOO_ROOT/PetAnimPackage/ManifestFiles")
    }

    fun isGameRunning(): Boolean {
        if (mode == Mode.NONE) return false
        val (rc, out) = exec("pidof $GAME_PKG")
        return rc == 0 && out.trim().isNotEmpty()
    }

    fun forceStopGame() {
        if (mode == Mode.NONE) return
        exec("am force-stop $GAME_PKG")
    }

    fun exists(remotePath: String): Boolean {
        if (mode == Mode.DIRECT) return File(remotePath).exists()
        val (rc, _) = exec("[ -e ${shellQuote(remotePath)} ]")
        return rc == 0
    }

    fun listNames(remoteDir: String): List<String> {
        if (mode == Mode.DIRECT) {
            return File(remoteDir).list()?.toList().orEmpty()
        }
        val (rc, out) = exec("ls -1 ${shellQuote(remoteDir)} 2>/dev/null")
        if (rc != 0 || out.isBlank()) return emptyList()
        return out.lines().map { it.trim() }.filter { it.isNotEmpty() }
    }

    /**
     * List all cached bundle hashes under `<YOO_ROOT>/<pkg>/CacheBundleFiles`.
     */
    fun listCachedBundleHashes(pkg: String): Set<String> {
        val base = "$YOO_ROOT/$pkg/CacheBundleFiles"
        if (mode == Mode.DIRECT) {
            val root = File(base)
            if (!root.isDirectory) return emptySet()
            val set = HashSet<String>()
            root.listFiles()?.forEach { sub ->
                sub.listFiles()?.forEach { hdir ->
                    if (File(hdir, "__data").isFile) set.add(hdir.name)
                }
            }
            return set
        }
        val (rc, out) = exec("find ${shellQuote(base)} -name __data 2>/dev/null")
        if (rc != 0 || out.isBlank()) return emptySet()
        val set = HashSet<String>()
        for (line in out.lines()) {
            val parts = line.trim().split('/')
            if (parts.size >= 2) set.add(parts[parts.size - 2])
        }
        return set
    }

    fun readBytes(remotePath: String): ByteArray {
        if (mode == Mode.DIRECT) return File(remotePath).readBytes()
        val tmp = File(xferDir, "r_${UUID.randomUUID()}.bin")
        try {
            val (rc, out) = exec("cp -f ${shellQuote(remotePath)} ${shellQuote(tmp.absolutePath)}")
            if (rc != 0 || !tmp.isFile) {
                throw IllegalStateException("读取游戏文件失败 ($rc): $remotePath — $out")
            }
            return tmp.readBytes()
        } finally {
            tmp.delete()
        }
    }

    fun copyToLocalFile(remotePath: String, localDst: File) {
        localDst.parentFile?.mkdirs()
        if (mode == Mode.DIRECT) {
            File(remotePath).copyTo(localDst, overwrite = true)
            return
        }
        val tmp = File(xferDir, "c_${UUID.randomUUID()}.bin")
        try {
            val (rc, out) = exec("cp -f ${shellQuote(remotePath)} ${shellQuote(tmp.absolutePath)}")
            if (rc != 0 || !tmp.isFile) {
                throw IllegalStateException("备份游戏文件失败 ($rc): $remotePath — $out")
            }
            tmp.copyTo(localDst, overwrite = true)
        } finally {
            tmp.delete()
        }
    }

    fun writeBytes(remotePath: String, data: ByteArray) {
        if (mode == Mode.DIRECT) {
            val dst = File(remotePath)
            dst.parentFile?.mkdirs()
            val tmp = File(dst.parentFile, ".tmp_${dst.name}")
            tmp.writeBytes(data)
            if (!tmp.renameTo(dst)) {
                dst.writeBytes(data)
                tmp.delete()
            }
            return
        }
        val tmp = File(xferDir, "w_${UUID.randomUUID()}.bin")
        try {
            tmp.writeBytes(data)
            val parent = remotePath.substringBeforeLast('/')
            val remoteTmp = "$parent/.tmp_${UUID.randomUUID().toString().take(8)}"
            val cmd = "mkdir -p ${shellQuote(parent)} && cp -f ${shellQuote(tmp.absolutePath)} ${shellQuote(remoteTmp)} && mv -f ${shellQuote(remoteTmp)} ${shellQuote(remotePath)}"
            val (rc, out) = exec(cmd)
            if (rc != 0) {
                throw IllegalStateException("写入游戏文件失败 ($rc): $remotePath — $out")
            }
        } finally {
            tmp.delete()
        }
    }

    fun removeFile(remotePath: String) {
        if (mode == Mode.DIRECT) {
            File(remotePath).delete()
            return
        }
        exec("rm -f ${shellQuote(remotePath)}")
    }
}
