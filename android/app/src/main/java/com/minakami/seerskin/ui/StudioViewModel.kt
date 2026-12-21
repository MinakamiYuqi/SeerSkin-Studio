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
import com.minakami.seerskin.BuildConfig
import com.minakami.seerskin.core.AndroidSkinEngine
import com.minakami.seerskin.core.PetAnimationEngine
import com.minakami.seerskin.storage.StorageBridge
import com.minakami.seerskin.storage.WirelessPairingService
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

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
    var petVideos by mutableStateOf<List<AndroidSkinEngine.PetVideoItem>>(emptyList())
        private set
    var liveStatusMap by mutableStateOf<Map<String, AndroidSkinEngine.LiveStatus>>(emptyMap())
        private set

    var showNoticeDialog by mutableStateOf(!prefs.getBoolean("hide_notice_v110", false))
    var hideNoticeNextTime by mutableStateOf(prefs.getBoolean("hide_notice_v110", false))
    var catalogOrderDesc by mutableStateOf(prefs.getBoolean("catalog_order_desc", true))
        private set

    var specialSummary by mutableStateOf<AndroidSkinEngine.SpecialCacheSummary?>(null)
        private set
    var showSpecialPullPrompt by mutableStateOf(false)
    var specialPullProgress by mutableStateOf<Pair<Int, Int>?>(null)
        private set
    private val batchCancelFlag = AtomicBoolean(false)
    private var hasPromptedSpecialThisSession = false

    val logs = mutableStateListOf<String>()

    init {
        appendLog("SeerSkin Studio 安卓版 v${BuildConfig.VERSION_NAME} 已启动（Minakami佑栖 & 哈基米）")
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
        prefs.edit().putBoolean("hide_notice_v110", dontShowAgain).apply()
        showNoticeDialog = false
        maybeShowSpecialPullPrompt()
    }

    fun maybeShowSpecialPullPrompt() {
        val summary = specialSummary ?: return
        if (!gameValid || showNoticeDialog || hasPromptedSpecialThisSession) return
        if (prefs.getBoolean("hide_special_pull_prompt", false)) return
        if (summary.uncachedPids.isNotEmpty()) {
            hasPromptedSpecialThisSession = true
            showSpecialPullPrompt = true
        }
    }

    fun dismissSpecialPullPrompt(dontAskAgain: Boolean) {
        if (dontAskAgain) {
            prefs.edit().putBoolean("hide_special_pull_prompt", true).apply()
        }
        showSpecialPullPrompt = false
    }

    fun cancelCurrentBatch() {
        batchCancelFlag.set(true)
        busyMessage = "正在中止当前批量拉取，请稍候..."
    }

    fun pullAllUncachedSpecialModels() {
        val summary = specialSummary
        val pids = summary?.uncachedPids.orEmpty()
        showSpecialPullPrompt = false
        if (pids.isEmpty()) {
            snackMessage = "所有有演出的特殊模型均已缓存！"
            return
        }
        if (isBusy) return
        batchCancelFlag.set(false)
        specialPullProgress = 0 to pids.size
        viewModelScope.launch {
            isBusy = true
            busyMessage = "准备拉取 ${pids.size} 只特殊模型..."
            try {
                val res = withContext(Dispatchers.IO) {
                    val out = engine.cacheSpecialAnimModels(
                        pids = pids,
                        cancelFlag = batchCancelFlag,
                        onProgress = { d, t, msg ->
                            viewModelScope.launch(Dispatchers.Main) {
                                specialPullProgress = d to t
                                busyMessage = msg
                            }
                        },
                    ) { appendLog(it) }
                    catalog = engine.loadCatalog(forceRefresh = false) { appendLog(it) }
                    specialSummary = engine.inspectSpecialAnimCacheSummary()
                    refreshLiveStateLocked()
                    out
                }
                snackMessage = res
            } catch (e: Throwable) {
                val err = e.message ?: e.javaClass.simpleName
                appendLog("[错误] 批量拉取特殊模型失败：$err")
                snackMessage = "拉取失败：$err"
            } finally {
                specialPullProgress = null
                isBusy = false
                busyMessage = ""
            }
        }
    }

    suspend fun loadPetAnimation(pid: String): PetAnimationEngine.LoadedPetAnimation =
        withContext(Dispatchers.IO) { engine.loadPetAnimation(pid) }

    suspend fun cachePetForPreview(pid: String) {
        withContext(Dispatchers.IO) {
            engine.cachePetsFromCdn(pid, includeHead = true, includeSkillTimeline = true) { appendLog(it) }
            catalog = engine.loadCatalog(forceRefresh = false) { appendLog(it) }
            specialSummary = try { engine.inspectSpecialAnimCacheSummary() } catch (_: Throwable) { null }
        }
    }

    suspend fun loadPetVideoForPreview(pid: String): AndroidSkinEngine.PetVideoPreviewInfo? =
        withContext(Dispatchers.IO) { engine.loadPetVideoForPreview(pid) }

    suspend fun cachePetVideoForPreview(pid: String) {
        withContext(Dispatchers.IO) {
            engine.cachePetVideoFromCdn(pid) { appendLog(it) }
            petVideos = try { engine.listAllPetVideos() } catch (_: Throwable) { petVideos }
        }
    }

    fun toggleCatalogOrder() {
        val next = !catalogOrderDesc
        catalogOrderDesc = next
        prefs.edit().putBoolean("catalog_order_desc", next).apply()
    }

    suspend fun loadAvatarBitmap(item: AndroidSkinEngine.PetCatalogItem): Bitmap? =
        withContext(Dispatchers.IO) { engine.getCatalogAvatarBitmap(item) }

    suspend fun loadAvatarBitmapByPid(pid: String): Bitmap? =
        withContext(Dispatchers.IO) { engine.getAvatarBitmapByPid(pid) }

    private fun refreshLiveStateLocked() {
        activeSwaps = engine.loadActiveSwaps()
        if (gameValid) {
            liveStatusMap = try { engine.inspectActiveLiveStatus() } catch (_: Throwable) { emptyMap() }
            petVideos = try { engine.listAllPetVideos() } catch (_: Throwable) { emptyList() }
        } else {
            liveStatusMap = emptyMap()
            petVideos = emptyList()
        }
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
                    if (gameValid) {
                        catalog = engine.loadCatalog(forceRefresh = forceReloadCatalog) { appendLog(it) }
                        specialSummary = try { engine.inspectSpecialAnimCacheSummary() } catch (_: Throwable) { null }
                    } else {
                        specialSummary = null
                    }
                    refreshLiveStateLocked()
                }
                maybeShowSpecialPullPrompt()
                appendLog("权限状态：${storageMode.label} | 游戏目录：${if (gameValid) "有效" else "待授权/未就绪"} | 演出视频：${petVideos.size} 支")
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
                specialSummary = try { engine.inspectSpecialAnimCacheSummary() } catch (_: Throwable) { null }
            }
            refreshLiveStateLocked()
            maybeShowSpecialPullPrompt()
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
                specialSummary = try { engine.inspectSpecialAnimCacheSummary() } catch (_: Throwable) { null }
            }
            refreshLiveStateLocked()
            maybeShowSpecialPullPrompt()
            "本机 ADB 连接成功（${if (gameValid) "已读取 ${catalog.size} 只精灵" else "请确认已安装官服赛尔号"}）！"
        }
    }

    fun cachePetsFromCdn(rawPids: String, includeHead: Boolean = true) {
        val cleaned = rawPids.trim()
        if (cleaned.isEmpty()) {
            snackMessage = "请输入要拉取缓存的精灵序号（逗号或空格分隔）"
            return
        }
        runTask("正在从官服 CDN 拉取精灵缓存并校验 MD5...") {
            val msg = engine.cachePetsFromCdn(
                rawPids = cleaned,
                includeHead = includeHead,
                onProgress = { p -> viewModelScope.launch(Dispatchers.Main) { busyMessage = p } },
            ) { appendLog(it) }
            catalog = engine.loadCatalog(forceRefresh = true) { appendLog(it) }
            specialSummary = try { engine.inspectSpecialAnimCacheSummary() } catch (_: Throwable) { null }
            refreshLiveStateLocked()
            msg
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
            refreshLiveStateLocked()
            msg
        }
    }

    fun applyBuiltinSkin(skinId: String, title: String, syncHead: Boolean) {
        runTask("正在合成「$title」高清 ASTC 贴图（首次约需数秒）...") {
            val msg = engine.applyBuiltinSkin(skinId, syncHead = syncHead) { appendLog(it) }
            refreshLiveStateLocked()
            builtinSkins = engine.listBuiltinSkins()
            msg
        }
    }

    fun injectCustomHeadFromUri(targetPid: String, uri: Uri) {
        runTask("正在转换并写入 200×200 自定义头像...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法读取所选图片")
            try {
                val msg = engine.injectCustomHead(targetPid, bmp) { appendLog(it) }
                refreshLiveStateLocked()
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
                refreshLiveStateLocked()
                msg
            } finally {
                bmp.recycle()
            }
        }
    }

    fun setPetVideoSpeed(pid: String, speed: Double, syncTimeline: Boolean, reencodeSmooth: Boolean = true) {
        val lbl = if (kotlin.math.abs(speed - 1.0) < 1e-3) "还原 1x 原速" else "调整为 ${if (speed == speed.toInt().toDouble()) speed.toInt() else speed}x 倍速"
        runTask("正在将 #$pid 演出视频$lbl${if (reencodeSmooth && kotlin.math.abs(speed - 1.0) >= 1e-3) "（流畅重编码）" else ""}...") {
            val msg = engine.setPetVideoSpeed(pid, speed, syncTimeline = syncTimeline, reencodeSmooth = reencodeSmooth) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun cachePetVideo(pid: String) {
        runTask("正在从官服 CDN 拉取 #$pid 官方视频包并校验 MD5...") {
            val msg = engine.cachePetVideoFromCdn(pid) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun setAllPetVideosSpeed(speed: Double, syncTimeline: Boolean, reencodeSmooth: Boolean = true) {
        val lbl = if (kotlin.math.abs(speed - 1.0) < 1e-3) "恢复全部已修改视频原速" else "一键全员 ${if (speed == speed.toInt().toDouble()) speed.toInt() else speed}x 加速（${if (reencodeSmooth) "720p30 流畅重编码" else "无损改头"}，未缓存项自动拉取）"
        runTask("正在$lbl...") {
            val msg = engine.setAllPetVideosSpeed(
                speed,
                syncTimeline = syncTimeline,
                reencodeSmooth = reencodeSmooth,
                onProgress = { p -> viewModelScope.launch(Dispatchers.Main) { busyMessage = p } },
            ) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun upgradeLegacySpeedVideos() {
        runTask("正在将旧版无损改头视频升级为 720p·30fps 流畅重编码...") {
            val msg = engine.upgradeLegacySpeedVideos(
                onProgress = { p -> viewModelScope.launch(Dispatchers.Main) { busyMessage = p } },
            ) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun replacePetVideoFromUri(pid: String, uri: Uri) {
        runTask("正在替换 #$pid 技能演出视频...") {
            val bytes = getApplication<Application>().contentResolver.openInputStream(uri)?.use { it.readBytes() }
                ?: throw IllegalArgumentException("无法读取所选 MP4 文件")
            val msg = engine.replacePetVideoMp4(pid, bytes, sourceLabel = "自定义演出.mp4") { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun restorePetVideo(pid: String) {
        runTask("正在还原 #$pid 演出视频与时间轴...") {
            val msg = engine.restorePetVideo(pid) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun applyPreset4950To1400871() {
        runTask("正在应用帝皇之戎跨架构 #4950 → #1400871（含演出路由注入）...") {
            val msg = engine.applyPreset4950To1400871 { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun applyCustomSpecialCall(targetPid: String, realId: String, transformId: String, syncHead: Boolean) {
        val t = targetPid.trim()
        val r = realId.trim()
        val tf = transformId.trim().ifEmpty { null }
        if (t.isEmpty() || r.isEmpty()) {
            snackMessage = "请填写目标精灵 ID 与借用本体模型 ID"
            return
        }
        val hp = if (syncHead) listOf(t to r) else emptyList()
        runTask("正在修改 #$t 多形态调用规则...") {
            val msg = engine.installSpecialCall(
                targetPid = t,
                realId = r,
                transformId = tf,
                headPairs = hp,
            ) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun reloadOne(pid: String, isVideo: Boolean) {
        runTask("正在重载 #$pid${if (isVideo) " 演出视频" else ""}...") {
            val msg = engine.reloadActiveItem(pid, isVideo) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun reloadAllInactive() {
        runTask("正在批量重载失效修改项...") {
            val msg = engine.reloadAllInactive { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun restoreOne(pid: String, isVideo: Boolean = false) {
        runTask("正在逐字节还原 #$pid${if (isVideo) " 演出视频" else ""} 官方原包...") {
            val msg = engine.restore(onlyPid = pid, onlyVideo = isVideo) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun restoreAll() {
        runTask("正在一键逐字节还原全部官方原包...") {
            val msg = engine.restore(onlyPid = null) { appendLog(it) }
            refreshLiveStateLocked()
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
