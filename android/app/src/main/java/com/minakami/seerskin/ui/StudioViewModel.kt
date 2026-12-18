package com.minakami.seerskin.ui

import android.app.Application
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.minakami.seerskin.core.AndroidSkinEngine
import com.minakami.seerskin.storage.StorageBridge
import com.minakami.seerskin.storage.WirelessPairingService
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class StudioViewModel(app: Application) : AndroidViewModel(app) {

    val bridge = StorageBridge(app.applicationContext)
    val engine = AndroidSkinEngine(app.applicationContext, bridge)
    private val prefs = app.getSharedPreferences("seerskin_prefs", Context.MODE_PRIVATE)

    var storageMode by mutableStateOf(StorageBridge.Mode.NONE)
        private set
    var gameValid by mutableStateOf(false)
        private set
    var shizukuInstalled by mutableStateOf(false)
        private set
    var isBusy by mutableStateOf(false)
        private set
    var busyMessage by mutableStateOf("")
        private set
    var snackMessage by mutableStateOf<String?>(null)
        private set

    var catalog by mutableStateOf<List<AndroidSkinEngine.PetCatalogItem>>(emptyList())
        private set
    var builtinSkins by mutableStateOf<List<AndroidSkinEngine.BuiltinSkinItem>>(emptyList())
        private set
    var activeSwaps by mutableStateOf<List<AndroidSkinEngine.ActiveSwapRecord>>(emptyList())
        private set

    var showNoticeDialog by mutableStateOf(!prefs.getBoolean("hide_notice_v1", false))
    var hideNoticeNextTime by mutableStateOf(prefs.getBoolean("hide_notice_v1", false))

    val logs = mutableStateListOf<String>()

    init {
        appendLog("SeerSkin Studio 安卓版 v1.0.0 已启动（Minakami佑栖 & 哈基米）")
        WirelessPairingService.onPairingEvent = { ok, msg ->
            viewModelScope.launch(Dispatchers.Main) {
                appendLog("[通知栏配对] $msg")
                snackMessage = msg
                if (ok) {
                    refreshEnvironment(forceReloadCatalog = true)
                }
            }
        }
        refreshEnvironment()
    }

    override fun onCleared() {
        WirelessPairingService.onPairingEvent = null
        super.onCleared()
    }

    fun appendLog(msg: String) {
        val ts = SimpleDateFormat("HH:mm:ss", Locale.CHINA).format(Date())
        viewModelScope.launch(Dispatchers.Main) {
            logs.add("[$ts] $msg")
            if (logs.size > 300) logs.removeAt(0)
        }
    }

    fun clearSnack() {
        snackMessage = null
    }

    fun dismissNotice(dontShowAgain: Boolean) {
        hideNoticeNextTime = dontShowAgain
        prefs.edit().putBoolean("hide_notice_v1", dontShowAgain).apply()
        showNoticeDialog = false
    }

    fun refreshEnvironment(forceReloadCatalog: Boolean = false) {
        viewModelScope.launch {
            isBusy = true
            busyMessage = "正在检测权限通道与赛尔号资源目录..."
            try {
                withContext(Dispatchers.IO) {
                    shizukuInstalled = bridge.isShizukuInstalledAndAlive()
                    storageMode = bridge.autoDetect()
                    gameValid = bridge.isGameInstalledAndValid()
                    builtinSkins = engine.listBuiltinSkins()
                    activeSwaps = engine.loadActiveSwaps()
                    if (gameValid) {
                        catalog = engine.loadCatalog(forceRefresh = forceReloadCatalog) { appendLog(it) }
                    }
                }
                appendLog("权限状态：${storageMode.label} | 游戏目录：${if (gameValid) "有效" else "待授权/未就绪"}")
            } catch (e: Throwable) {
                appendLog("[错误] 初始化异常：${e.message}")
                snackMessage = "初始化异常：${e.message}"
            } finally {
                isBusy = false
                busyMessage = ""
            }
        }
    }

    fun requestShizuku() {
        viewModelScope.launch {
            val ok = withContext(Dispatchers.IO) { bridge.requestShizukuPermission() }
            if (ok) {
                snackMessage = "Shizuku 已连接成功！"
                refreshEnvironment(forceReloadCatalog = true)
            } else if (!bridge.isShizukuInstalledAndAlive()) {
                snackMessage = "未检测到运行中的 Shizuku，可直接使用上方「内置无线调试」无需装 Shizuku！"
            } else {
                snackMessage = "请在弹窗中允许 Shizuku 授权后点击「重新检测」"
            }
        }
    }

    fun pairWirelessAdb(pairPortStr: String, code: String, connectPortStr: String) {
        val pPort = pairPortStr.trim().toIntOrNull()
        if (pPort == null || pPort !in 1..65535 || code.trim().length < 4) {
            snackMessage = "请填写正确的配对端口（如 37123）与 6 位配对码"
            return
        }
        val cPort = connectPortStr.trim().toIntOrNull()
        runTask("正在配对并连接本机无线调试...") {
            val msg = bridge.pairAndConnectWirelessAdb(pPort, code.trim(), cPort)
            appendLog("[无线调试] $msg")
            storageMode = bridge.mode
            gameValid = bridge.isGameInstalledAndValid()
            builtinSkins = engine.listBuiltinSkins()
            activeSwaps = engine.loadActiveSwaps()
            if (gameValid) {
                catalog = engine.loadCatalog(forceRefresh = true) { appendLog(it) }
            }
            msg
        }
    }

    fun connectAdbPort(portStr: String) {
        val port = portStr.trim().toIntOrNull()
        runTask(if (port != null) "正在连接本机 ADB 端口 $port..." else "正在自动搜索已配对的无线调试端口...") {
            val ok = if (port != null && port in 1..65535) {
                bridge.connectLocalAdbPort(port)
            } else {
                bridge.autoConnectWirelessAdb()
            }
            if (!ok) throw IllegalStateException("连接失败，请确认已开启无线调试或输入无线调试主界面的正确端口号")
            storageMode = bridge.mode
            gameValid = bridge.isGameInstalledAndValid()
            builtinSkins = engine.listBuiltinSkins()
            activeSwaps = engine.loadActiveSwaps()
            if (gameValid) {
                catalog = engine.loadCatalog(forceRefresh = true) { appendLog(it) }
            }
            "本机 ADB 连接成功（${if (gameValid) "已读取 ${catalog.size} 只精灵" else "请确认已安装官服赛尔号"}）！"
        }
    }

    fun performSwap(targetPid: String, skinPid: String, syncHead: Boolean, pairTransform: Boolean) {
        val t = targetPid.trim()
        val s = skinPid.trim()
        if (t.isEmpty() || s.isEmpty()) {
            snackMessage = "请先填写目标精灵和皮肤精灵序号"
            return
        }
        val pairs = mutableListOf(t to s)
        if (pairTransform) {
            val tItem = catalog.firstOrNull { it.id == t }
            val sItem = catalog.firstOrNull { it.id == s }
            if (tItem != null && tItem.transform > 0) {
                val sTrans = if (sItem != null && sItem.transform > 0) sItem.transform.toString() else s
                pairs.add(tItem.transform.toString() to sTrans)
            }
        }
        runTask("正在写入换肤模型与清单...") {
            val msg = engine.swapPets(pairs, syncHead = syncHead) { appendLog(it) }
            activeSwaps = engine.loadActiveSwaps()
            msg
        }
    }

    fun applyBuiltinSkin(skinId: String, title: String, syncHead: Boolean) {
        runTask("正在合成「$title」高清 ASTC 贴图（首次约需数秒）...") {
            val msg = engine.applyBuiltinSkin(skinId, syncHead = syncHead) { appendLog(it) }
            activeSwaps = engine.loadActiveSwaps()
            builtinSkins = engine.listBuiltinSkins()
            msg
        }
    }

    fun injectCustomHeadFromUri(targetPid: String, uri: Uri) {
        runTask("正在转换并写入 200×200 自定义头像...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法读取所选图片")
            try {
                val msg = engine.injectCustomHead(targetPid, bmp) { appendLog(it) }
                activeSwaps = engine.loadActiveSwaps()
                msg
            } finally {
                bmp.recycle()
            }
        }
    }

    fun applyCustomAtlasFromUri(targetPid: String, uri: Uri) {
        runTask("正在回编自定义高清图集并写入游戏...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法读取所选图集图片")
            try {
                val msg = engine.applyCustomAtlas(targetPid, bmp) { appendLog(it) }
                activeSwaps = engine.loadActiveSwaps()
                msg
            } finally {
                bmp.recycle()
            }
        }
    }

    fun restoreOne(pid: String) {
        runTask("正在逐字节还原 #$pid 官方原包...") {
            val msg = engine.restore(onlyPid = pid) { appendLog(it) }
            activeSwaps = engine.loadActiveSwaps()
            msg
        }
    }

    fun restoreAll() {
        runTask("正在一键逐字节还原全部官方原包...") {
            val msg = engine.restore(onlyPid = null) { appendLog(it) }
            activeSwaps = engine.loadActiveSwaps()
            msg
        }
    }

    private fun decodeBitmapFromUri(uri: Uri): Bitmap? {
        return getApplication<Application>().contentResolver.openInputStream(uri)?.use {
            BitmapFactory.decodeStream(it)
        }
    }

    private fun runTask(label: String, block: suspend () -> String) {
        if (isBusy) return
        viewModelScope.launch {
            isBusy = true
            busyMessage = label
            try {
                val res = withContext(Dispatchers.IO) { block() }
                snackMessage = res
            } catch (e: Throwable) {
                val err = e.message ?: e.javaClass.simpleName
                appendLog("[错误] $err")
                snackMessage = "操作失败：$err"
            } finally {
                isBusy = false
                busyMessage = ""
            }
        }
    }
}
