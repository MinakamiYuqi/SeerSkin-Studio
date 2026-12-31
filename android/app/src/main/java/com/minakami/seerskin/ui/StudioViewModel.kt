package com.minakami.seerskin.ui

import android.app.Application
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.minakami.seerskin.BuildConfig
import com.minakami.seerskin.core.AndroidSkinEngine
import com.minakami.seerskin.core.AppUpdater
import com.minakami.seerskin.core.AvatarDressupEngine
import com.minakami.seerskin.core.BatchImportEngine
import com.minakami.seerskin.core.CommunitySwfRepository
import com.minakami.seerskin.core.ModesEngine
import com.minakami.seerskin.core.ModesTables
import com.minakami.seerskin.core.PetAnimationEngine
import com.minakami.seerskin.core.ProfileManager
import com.minakami.seerskin.core.SeerPlanRepository
import com.minakami.seerskin.core.SwfBundleCompiler
import com.minakami.seerskin.core.SwfParser
import com.minakami.seerskin.core.ThemePackEngine
import com.minakami.seerskin.core.UpdateRadarEngine
import com.minakami.seerskin.core.WeeklyDigestPoster
import com.minakami.seerskin.storage.StorageBridge
import com.minakami.seerskin.storage.WirelessPairingService
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.net.HttpURLConnection
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference

class StudioViewModel(app: Application) : AndroidViewModel(app) {

    val bridge = StorageBridge(app.applicationContext)
    val engine = AndroidSkinEngine(app.applicationContext, bridge)
    val modesEngine = ModesEngine(app.applicationContext, bridge, engine)
    val radarEngine = UpdateRadarEngine(app.applicationContext, engine)
    val themePackEngine = ThemePackEngine(app.applicationContext, engine, modesEngine)
    val profileManager = ProfileManager(app.applicationContext, themePackEngine, engine, modesEngine)
    val avatarDressupEngine = AvatarDressupEngine(app.applicationContext, engine)
    val weeklyDigestPoster = WeeklyDigestPoster(app.applicationContext, engine)
    val batchImportEngine = BatchImportEngine(app.applicationContext, engine, modesEngine)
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
    var battleVideoAudioEnabled by mutableStateOf(false)
        private set
    var liveStatusMap by mutableStateOf<Map<String, AndroidSkinEngine.LiveStatus>>(emptyMap())
        private set

    var showNoticeDialog by mutableStateOf(!prefs.getBoolean("hide_notice_v110", false))
    var hideNoticeNextTime by mutableStateOf(prefs.getBoolean("hide_notice_v110", false))
    var themeMode by mutableStateOf(ThemeMode.fromKey(prefs.getString("theme_mode", ThemeMode.DARK.key)))
        private set
    var autoCheckUpdate by mutableStateOf(prefs.getBoolean("auto_check_update", true))
        private set
    var autoReloadOnStart by mutableStateOf(prefs.getBoolean("auto_reload_on_start", true))
        private set
    var updateInfo by mutableStateOf<AppUpdater.UpdateCheckResult?>(null)
        private set
    var updateChecking by mutableStateOf(false)
        private set
    var updateDownloadProgress by mutableStateOf<AppUpdater.DownloadProgress?>(null)
        private set
    private var updateDownloadJob: Job? = null
    private val updateDlCancelFlag = AtomicBoolean(false)
    private var updateNotifiedVersion: String = ""
    var catalogOrderDesc by mutableStateOf(prefs.getBoolean("catalog_order_desc", true))
        private set

    var specialSummary by mutableStateOf<AndroidSkinEngine.SpecialCacheSummary?>(null)
        private set
    var showSpecialPullPrompt by mutableStateOf(false)
    var specialPullProgress by mutableStateOf<Pair<Int, Int>?>(null)
        private set
    private val batchCancelFlag = AtomicBoolean(false)
    private val swfCancelFlag = AtomicBoolean(false)
    private val resumeProbeRunning = AtomicBoolean(false)
    @Volatile
    private var lastResumeProbeMs: Long = 0L
    private var hasPromptedSpecialThisSession = false

    var selectedMainTab by mutableIntStateOf(0)
    var selectedWorkshopSubTab by mutableIntStateOf(0)
    var selectedStyleSection by mutableIntStateOf(0)
    var pendingAvatarDressupSubTab by mutableIntStateOf(0)
    var pendingAvatarFlyId by mutableStateOf<String?>(null)
    var selectedSumoSubTab by mutableIntStateOf(0)
    var selectedAutocardSubTab by mutableIntStateOf(0)
    var selectedManageSubTab by mutableIntStateOf(0)
    var pendingCatalogSearch by mutableStateOf<String?>(null)

    // v2.0.0 Profiles, Compare Slider, Batch Import & Weekly Digest Poster
    data class CompareDialogState(
        val title: String,
        val beforeLabel: String,
        val afterLabel: String,
        val beforeBitmap: Bitmap? = null,
        val afterBitmap: Bitmap? = null,
        val loading: Boolean = true,
    )
    var profileSlots by mutableStateOf<List<ProfileManager.ProfileSlot>>(emptyList())
        private set
    var activeProfileId by mutableStateOf<String?>(null)
        private set
    var activeCompare by mutableStateOf<CompareDialogState?>(null)
        private set
    var showBatchImportDialog by mutableStateOf(false)
    var batchImportCategory by mutableStateOf(BatchImportEngine.CAT_PET_TYPE)
    var posterGenerating by mutableStateOf(false)
        private set

    // Somua / AutoCard / LittleHero states
    var sumoCatalog by mutableStateOf<List<ModesEngine.SumoCatalogItem>>(emptyList())
        private set
    var masterSomuaMeta by mutableStateOf<ModesEngine.MasterSomuaMeta?>(null)
        private set
    var sumoVault by mutableStateOf<List<ModesEngine.SumoDiyPreset>>(emptyList())
        private set
    var sumoDialogues by mutableStateOf<ModesEngine.SumoDialoguesSnapshot?>(null)
        private set
    var autocardCatalog by mutableStateOf<ModesEngine.AutocardCatalog?>(null)
        private set
    var lhDossier by mutableStateOf<ModesEngine.LhDossierSnapshot?>(null)
        private set
    var activeModes by mutableStateOf<List<ModesEngine.ActiveModeRecord>>(emptyList())
        private set
    var modeLiveStatusMap by mutableStateOf<Map<String, Boolean>>(emptyMap())
        private set
    var activeStickerPreview by mutableStateOf<Pair<ModesEngine.SpinePreviewPayload, Boolean>?>(null)

    // v1.7.0 Style, Mintmark, Profile Dynamic Spine, Battle Scene & Lobby/BGM snapshot
    var styleSnapshot by mutableStateOf<ModesEngine.StyleStudioSnapshot?>(null)
        private set
    var styleLoading by mutableStateOf(false)
        private set
    var radarOverview by mutableStateOf<UpdateRadarEngine.LatestHighlight?>(null)
        private set
    var radarDiff by mutableStateOf<UpdateRadarEngine.RadarDiffResult?>(null)
        private set
    var radarLoading by mutableStateOf(false)
        private set

    var communitySnapshot by mutableStateOf<CommunitySwfRepository.CatalogSnapshot?>(null)
        private set
    var seerPlanItems by mutableStateOf<List<SeerPlanRepository.SeerPlanItem>>(emptyList())
        private set
    var seerPlanDlProgress by mutableStateOf<SeerPlanRepository.DownloadProgress?>(null)
        private set
    private var seerPlanDlJob: Job? = null
    private val seerPlanDlCancelFlag = AtomicBoolean(false)
    var compiledSwfBundles by mutableStateOf<List<SwfBundleCompiler.CompiledBundleItem>>(emptyList())
        private set
    var currentSwfFile by mutableStateOf<File?>(null)
        private set
    var currentSwfInspect by mutableStateOf<SwfParser.SwfInspectResult?>(null)
        private set
    var swfSourceMode by mutableStateOf("local")
        private set
    var swfSourcePid by mutableStateOf("")
        private set
    var swfSourceCommunityId by mutableStateOf("")
        private set
    var swfPreferredZoom by mutableStateOf(1.5f)
        private set
    var swfCompileProgress by mutableStateOf<Pair<Int, String>?>(null)
        private set
    var swfDownloadProgress by mutableStateOf<CommunitySwfRepository.SwfDownloadProgress?>(null)
        private set
    private var swfDownloadJob: Job? = null
    private val swfDlPauseFlag = AtomicBoolean(false)
    private val swfDlCancelFlag = AtomicBoolean(false)
    private val swfDlConnRef = AtomicReference<HttpURLConnection?>(null)
    private var swfDlQueueItems: List<CommunitySwfRepository.CommunitySwfItem> = emptyList()
    private var swfDlQueueSendToWorkshop: Boolean = false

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
        if (autoCheckUpdate) {
            checkForAppUpdate(silent = true)
        }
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

    fun updateThemeMode(mode: ThemeMode) {
        themeMode = mode
        prefs.edit().putString("theme_mode", mode.key).apply()
        snackMessage = "已切换为「${mode.label}」"
    }

    fun toggleLightDarkTheme() {
        val next = if (AppThemeState.isDark) ThemeMode.LIGHT else ThemeMode.DARK
        updateThemeMode(next)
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
        val ctx = getApplication<Application>()
        activeSwaps = engine.loadActiveSwaps()
        activeModes = modesEngine.loadActiveModes()
        sumoVault = modesEngine.loadSumoDiyVault()
        compiledSwfBundles = try { SwfBundleCompiler.listCompiledBundles(ctx) } catch (_: Throwable) { emptyList() }
        communitySnapshot = try {
            CommunitySwfRepository.loadCatalog(ctx, refreshRemote = false) { appendLog(it) }
        } catch (_: Throwable) {
            communitySnapshot
        }
        seerPlanItems = try {
            SeerPlanRepository.loadCatalog(ctx).second
        } catch (_: Throwable) {
            seerPlanItems
        }
        if (gameValid) {
            liveStatusMap = try { engine.inspectActiveLiveStatus() } catch (_: Throwable) { emptyMap() }
            modeLiveStatusMap = try { modesEngine.inspectLiveStatus() } catch (_: Throwable) { emptyMap() }
            petVideos = try { engine.listAllPetVideos() } catch (_: Throwable) { emptyList() }
            battleVideoAudioEnabled = try { engine.getBattleVideoAudioEnabled() } catch (_: Throwable) { false }
        } else {
            liveStatusMap = emptyMap()
            modeLiveStatusMap = emptyMap()
            petVideos = emptyList()
            battleVideoAudioEnabled = false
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
                    // Auto-reload inactive items on startup when game is closed (mirrors PC weekly-update guard)
                    if (gameValid && autoReloadOnStart && !bridge.isGameRunning()) {
                        val swapBad = liveStatusMap.values.count { !it.live }
                        val modeBad = modeLiveStatusMap.values.count { !it }
                        if (swapBad > 0 || modeBad > 0) {
                            withContext(Dispatchers.Main) {
                                busyMessage = "检测到游戏更新导致 ${swapBad + modeBad} 项失效，正在自动重载..."
                            }
                            appendLog("[自动重载] 检测到 ${swapBad + modeBad} 项失效（精灵 $swapBad + 装扮/模式 $modeBad），自动开始重施...")
                            if (swapBad > 0) {
                                try { engine.reloadAllInactive { appendLog(it) } } catch (e: Throwable) {
                                    appendLog("[自动重载] 精灵部分异常：${e.message}")
                                }
                            }
                            if (modeBad > 0) {
                                try { modesEngine.reloadAllInactiveModes { appendLog(it) } } catch (e: Throwable) {
                                    appendLog("[自动重载] 装扮/模式部分异常：${e.message}")
                                }
                            }
                            refreshLiveStateLocked()
                            val remain = liveStatusMap.values.count { !it.live } + modeLiveStatusMap.values.count { !it }
                            val done = (swapBad + modeBad - remain).coerceAtLeast(0)
                            withContext(Dispatchers.Main) {
                                snackMessage = if (remain == 0) {
                                    "🔄 检测到游戏更新，已自动重施全部 $done 项修改！"
                                } else {
                                    "🔄 已自动重施 $done 项，另有 $remain 项可在「管理 → 已生效」查看"
                                }
                            }
                        }
                    }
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

    /**
     * Silent background liveness check & auto-heal when returning to foreground
     * (e.g., after locking screen, playing the game, or toggling Wireless Debugging).
     */
    fun onAppResumed() {
        if (isBusy) return
        val now = System.currentTimeMillis()
        if (now - lastResumeProbeMs < 4_000L) return
        if (!resumeProbeRunning.compareAndSet(false, true)) return
        lastResumeProbeMs = now

        val prevMode = storageMode
        val hadCatalog = catalog.isNotEmpty()
        viewModelScope.launch {
            try {
                val alive = withContext(Dispatchers.IO) {
                    bridge.ensureLocalAdbAliveOrReconnect()
                }
                val newMode = bridge.mode
                if (newMode != prevMode) {
                    storageMode = newMode
                    if (alive && newMode == StorageBridge.Mode.LOCAL_ADB) {
                        appendLog("[自动重连] 切回前台时已自动恢复无线调试连接")
                        if (!hadCatalog || !gameValid) {
                            refreshEnvironment(forceReloadCatalog = true)
                            return@launch
                        }
                    } else if (!alive && prevMode == StorageBridge.Mode.LOCAL_ADB) {
                        gameValid = false
                        appendLog("[连接提示] 检测到后台期间无线调试已断开，请在「管理 → 权限设置」点「免分屏：通知栏配对 / 自动连接」快速恢复")
                        return@launch
                    }
                }
                // Check for weekly update invalidation after user exits game and returns to SeerSkin Studio
                if (gameValid && autoReloadOnStart) {
                    val needAutoReload = withContext(Dispatchers.IO) {
                        if (bridge.isGameRunning()) return@withContext false
                        engine.invalidateManifestCache()
                        refreshLiveStateLocked()
                        liveStatusMap.values.any { !it.live } || modeLiveStatusMap.values.any { !it }
                    }
                    if (needAutoReload) {
                        reloadAllInactive()
                    }
                }
            } catch (_: Throwable) {
            } finally {
                resumeProbeRunning.set(false)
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

    fun performSwap(
        targetPidsRaw: String,
        skinPid: String,
        syncHead: Boolean,
        pairTransform: Boolean,
        customHeadBitmap: Bitmap? = null,
    ) {
        val targets = try {
            AndroidSkinEngine.parsePetIdList(targetPidsRaw)
        } catch (e: Throwable) {
            snackMessage = e.message ?: "目标精灵序号格式不正确"
            return
        }
        val s = skinPid.trim().removePrefix("#").trim()
        if (targets.isEmpty() || s.isEmpty()) {
            snackMessage = "请先选择要替换的目标精灵和皮肤外观"
            return
        }
        val sItem = catalog.firstOrNull { it.id == s }
        val pairs = mutableListOf<Pair<String, String>>()
        for (t in targets) {
            pairs.add(t to s)
            if (pairTransform) {
                val tItem = catalog.firstOrNull { it.id == t }
                if (tItem != null && tItem.transform > 0) {
                    val sTrans = if (sItem != null && sItem.transform > 0) sItem.transform.toString() else s
                    pairs.add(tItem.transform.toString() to sTrans)
                }
            }
        }
        val title = if (targets.size > 1) "正在批量为 ${targets.size} 只精灵写入换肤与清单..." else "正在写入换肤模型与清单..."
        val headCopy = customHeadBitmap?.let {
            if (!it.isRecycled) it.copy(Bitmap.Config.ARGB_8888, false) else null
        }
        runTask(title) {
            try {
                val msg = engine.swapPets(pairs, syncHead = syncHead, customHeadBitmap = headCopy) { appendLog(it) }
                refreshLiveStateLocked()
                msg
            } finally {
                headCopy?.recycle()
            }
        }
    }

    suspend fun loadAvatarEditorSources(
        targetPid: String,
        skinPidHint: String = "",
        localBundlePath: String = "",
    ): AndroidSkinEngine.AvatarSourceCandidates = withContext(Dispatchers.IO) {
        engine.loadAvatarEditorSources(
            targetPid = targetPid,
            skinPidHint = skinPidHint,
            localBundlePath = localBundlePath,
            log = { appendLog(it) },
        )
    }

    suspend fun decodeGalleryBitmap(uri: Uri): Bitmap? = withContext(Dispatchers.IO) {
        try {
            decodeBitmapFromUri(uri)
        } catch (_: Throwable) {
            null
        }
    }

    fun updatePetHeadOnly(targetPidsRaw: String, croppedHead200: Bitmap) {
        val targets = try {
            AndroidSkinEngine.parsePetIdList(targetPidsRaw)
        } catch (e: Throwable) {
            snackMessage = e.message ?: "目标精灵序号格式不正确"
            return
        }
        if (targets.isEmpty()) {
            snackMessage = "请先选择至少一只目标精灵"
            return
        }
        val copy = if (!croppedHead200.isRecycled) croppedHead200.copy(Bitmap.Config.ARGB_8888, false) else return
        runTask("正在原地更新 200×200 头像（保留当前模型，共 ${targets.size} 只）...") {
            try {
                var ok = 0
                val fails = ArrayList<String>()
                var lastMsg = ""
                for ((idx, pid) in targets.withIndex()) {
                    if (targets.size > 1) {
                        withContext(Dispatchers.Main) { busyMessage = "正在更新头像 (${idx + 1}/${targets.size}) #$pid..." }
                    }
                    try {
                        lastMsg = engine.updatePetHeadOnly(pid, copy) { appendLog(it) }
                        ok++
                    } catch (e: Throwable) {
                        fails.add("#$pid(${e.message})")
                        appendLog("[改头像] #$pid 失败：${e.message}")
                    }
                }
                refreshLiveStateLocked()
                when {
                    targets.size == 1 && ok == 1 -> lastMsg
                    fails.isEmpty() -> "已原地更新全部 $ok 只精灵的 200×200 头像（保留模型不变），重开游戏生效！"
                    ok > 0 -> "已更新 $ok / ${targets.size} 只头像，部分失败：${fails.take(2).joinToString("；")}"
                    else -> throw IllegalStateException(fails.firstOrNull() ?: "更新头像失败")
                }
            } finally {
                copy.recycle()
            }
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

    fun injectCustomHeadFromUri(targetPidsRaw: String, uri: Uri) {
        val targets = try {
            AndroidSkinEngine.parsePetIdList(targetPidsRaw)
        } catch (e: Throwable) {
            snackMessage = e.message ?: "目标精灵序号格式不正确"
            return
        }
        if (targets.isEmpty()) {
            snackMessage = "请先选择至少一只目标精灵"
            return
        }
        runTask("正在转换并写入 200×200 自定义头像（共 ${targets.size} 只）...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法读取所选图片")
            try {
                var ok = 0
                val fails = ArrayList<String>()
                var lastMsg = ""
                for ((idx, pid) in targets.withIndex()) {
                    if (targets.size > 1) {
                        withContext(Dispatchers.Main) { busyMessage = "正在写入自定义头像 (${idx + 1}/${targets.size}) #$pid..." }
                    }
                    try {
                        lastMsg = engine.injectCustomHead(pid, bmp) { appendLog(it) }
                        ok++
                    } catch (e: Throwable) {
                        fails.add("#$pid(${e.message})")
                        appendLog("[自定义头像] #$pid 失败：${e.message}")
                    }
                }
                refreshLiveStateLocked()
                when {
                    targets.size == 1 && ok == 1 -> lastMsg
                    fails.isEmpty() -> "已成功为全部 $ok 只精灵写入 200×200 自定义头像，重启游戏生效！"
                    ok > 0 -> "已写入 $ok / ${targets.size} 只头像，部分失败：${fails.take(2).joinToString("；")}"
                    else -> throw IllegalStateException(fails.firstOrNull() ?: "写入失败")
                }
            } finally {
                bmp.recycle()
            }
        }
    }

    fun applyCustomAtlasFromUri(targetPidsRaw: String, uri: Uri) {
        val targets = try {
            AndroidSkinEngine.parsePetIdList(targetPidsRaw)
        } catch (e: Throwable) {
            snackMessage = e.message ?: "目标精灵序号格式不正确"
            return
        }
        if (targets.isEmpty()) {
            snackMessage = "请先选择至少一只目标精灵"
            return
        }
        runTask("正在回编自定义高清图集并写入游戏（共 ${targets.size} 只）...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法读取所选图集图片")
            try {
                var ok = 0
                val fails = ArrayList<String>()
                var lastMsg = ""
                for ((idx, pid) in targets.withIndex()) {
                    if (targets.size > 1) {
                        withContext(Dispatchers.Main) { busyMessage = "正在回编图集 (${idx + 1}/${targets.size}) #$pid..." }
                    }
                    try {
                        lastMsg = engine.applyCustomAtlas(pid, bmp) { appendLog(it) }
                        ok++
                    } catch (e: Throwable) {
                        fails.add("#$pid(${e.message})")
                        appendLog("[自定义图集] #$pid 失败：${e.message}")
                    }
                }
                refreshLiveStateLocked()
                when {
                    targets.size == 1 && ok == 1 -> lastMsg
                    fails.isEmpty() -> "已成功为全部 $ok 只精灵回填自定义图集，重启游戏生效！"
                    ok > 0 -> "已回填 $ok / ${targets.size} 只图集，部分失败：${fails.take(2).joinToString("；")}"
                    else -> throw IllegalStateException(fails.firstOrNull() ?: "回填失败")
                }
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
        runTask("正在批量重载全部失效修改项...") {
            val swapInactive = engine.inspectActiveLiveStatus().values.count { !it.live }
            val modeInactive = modesEngine.inspectLiveStatus().values.count { !it }
            val parts = ArrayList<String>()
            if (swapInactive > 0) {
                parts.add(engine.reloadAllInactive { appendLog(it) })
            }
            if (modeInactive > 0) {
                val (okM, totM) = modesEngine.reloadAllInactiveModes { appendLog(it) }
                parts.add("装扮/苏摩/群星牌已重施 $okM / $totM 项")
            }
            refreshLiveStateLocked()
            if (styleSnapshot != null) {
                styleSnapshot = runCatching { modesEngine.loadStyleStudioSnapshot() }.getOrElse { styleSnapshot }
            }
            if (parts.isEmpty()) "全部活跃项均已生效，无需重载！" else parts.joinToString("；")
        }
    }

    fun reloadModeRecord(recordId: String) {
        runTask("正在重施该条装扮/模式修改...") {
            val msg = modesEngine.reloadModeRecord(recordId) { appendLog(it) }
            refreshLiveStateLocked()
            if (styleSnapshot != null) {
                styleSnapshot = runCatching { modesEngine.loadStyleStudioSnapshot() }.getOrElse { styleSnapshot }
            }
            msg
        }
    }

    fun reloadAllInactiveModes() {
        runTask("正在批量重施失效的装扮/苏摩/群星牌修改...") {
            val (okM, totM) = modesEngine.reloadAllInactiveModes { appendLog(it) }
            refreshLiveStateLocked()
            if (styleSnapshot != null) {
                styleSnapshot = runCatching { modesEngine.loadStyleStudioSnapshot() }.getOrElse { styleSnapshot }
            }
            if (totM == 0) "全部装扮/模式项均已生效！" else "已完成重施 $okM / $totM 项失效装扮/模式修改！"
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
            runCatching { avatarDressupEngine.restoreAll { appendLog(it) } }
            refreshLiveStateLocked()
            msg
        }
    }

    // ------------------------------------------------------------------
    // v1.3.0 Native Flash .swf Compiler & Community SWF Showcase
    // ------------------------------------------------------------------
    fun refreshCommunitySwf(remote: Boolean = true) {
        runTask(if (remote) "正在从云端镜像同步玩家自制 SWF 目录..." else "正在刷新本地自制 SWF 缓存状态...") {
            val ctx = getApplication<Application>()
            compiledSwfBundles = SwfBundleCompiler.listCompiledBundles(ctx)
            val snap = CommunitySwfRepository.loadCatalog(ctx, refreshRemote = remote) { appendLog(it) }
            communitySnapshot = snap
            if (remote && snap.remoteStatus.startsWith("updated:")) {
                "已同步云端最新目录（共 ${snap.items.size} 款）！"
            } else if (remote && snap.remoteStatus == "error") {
                "云端刷新失败，已展示内置基线（${snap.items.size} 款）：${snap.remoteError}"
            } else {
                "已刷新列表（共 ${snap.items.size} 款）"
            }
        }
    }

    fun downloadCommunitySwf(item: CommunitySwfRepository.CommunitySwfItem, sendToWorkshop: Boolean = false) {
        startCommunitySwfDownloadQueue(listOf(item), sendToWorkshop = sendToWorkshop)
    }

    fun downloadCommunityGroup(items: List<CommunitySwfRepository.CommunitySwfItem>) {
        val pending = items.filter { !it.downloaded }.ifEmpty { items }
        startCommunitySwfDownloadQueue(pending, sendToWorkshop = false)
    }

    private fun startCommunitySwfDownloadQueue(
        items: List<CommunitySwfRepository.CommunitySwfItem>,
        sendToWorkshop: Boolean,
    ) {
        if (items.isEmpty()) return
        // Cancel any previous running download cleanly first
        if (swfDownloadJob?.isActive == true) {
            swfDlCancelFlag.set(true)
            viewModelScope.launch(Dispatchers.IO) {
                try { swfDlConnRef.get()?.disconnect() } catch (_: Throwable) {}
            }
            swfDownloadJob?.cancel()
        }

        swfDlQueueItems = items
        swfDlQueueSendToWorkshop = sendToWorkshop
        swfDlPauseFlag.set(false)
        swfDlCancelFlag.set(false)

        val first = items.first()
        val ctx = getApplication<Application>()
        swfDownloadProgress = CommunitySwfRepository.SwfDownloadProgress(
            itemId = first.id,
            title = first.title,
            sourceId = "gh_proxy",
            downloadedBytes = CommunitySwfRepository.getPartialBytes(ctx, first.filename),
            totalBytes = first.sizeBytes,
            speedBytesPerSec = 0L,
            paused = false,
            statusText = "准备连接国内加速节点...",
            queueIndex = 1,
            queueTotal = items.size,
        )

        swfDownloadJob = viewModelScope.launch {
            try {
                var lastDlItem: CommunitySwfRepository.CommunitySwfItem? = null
                var lastSrcId = ""
                var okCnt = 0
                for ((idx, it) in items.withIndex()) {
                    val (dlItem, srcId) = withContext(Dispatchers.IO) {
                        CommunitySwfRepository.downloadItemSwf(
                            context = ctx,
                            itemId = it.id,
                            pauseFlag = swfDlPauseFlag,
                            cancelFlag = swfDlCancelFlag,
                            activeConnRef = swfDlConnRef,
                            queueIndex = idx + 1,
                            queueTotal = items.size,
                            onProgress = { prog ->
                                viewModelScope.launch(Dispatchers.Main) {
                                    if (!swfDlCancelFlag.get()) {
                                        swfDownloadProgress = prog
                                    }
                                }
                            },
                            log = { appendLog(it) },
                        )
                    }
                    lastDlItem = dlItem
                    lastSrcId = srcId
                    okCnt++
                    // Refresh snapshot after each item completes
                    val updatedSnap = withContext(Dispatchers.IO) {
                        CommunitySwfRepository.loadCatalog(ctx, refreshRemote = false)
                    }
                    communitySnapshot = updatedSnap
                }

                swfDownloadProgress = null
                swfDlQueueItems = emptyList()

                if (sendToWorkshop && items.size == 1 && lastDlItem != null && lastDlItem.localSwfPath.isNotEmpty()) {
                    runTask("正在解析「${lastDlItem.title}」SWF 动作与部件...") {
                        val f = File(lastDlItem.localSwfPath)
                        inspectSwfFileInternal(
                            file = f,
                            sourceMode = "community",
                            sourcePid = lastDlItem.targetPid,
                            sourceCommunityId = lastDlItem.id,
                            preferredZoom = lastDlItem.recommendedZoom.toFloat(),
                        )
                        withContext(Dispatchers.Main) {
                            selectedMainTab = 3
                            selectedWorkshopSubTab = 2
                        }
                        "已从 $lastSrcId 下载并载入「${lastDlItem.title}」，请点下方开始转换！"
                    }
                } else {
                    snackMessage = if (items.size > 1) {
                        "已完成全部 $okCnt 份 SWF 缓存！"
                    } else {
                        "已从 $lastSrcId 缓存「${lastDlItem?.title ?: first.title}」！"
                    }
                }
            } catch (e: CommunitySwfRepository.DownloadPausedException) {
                val cur = swfDownloadProgress
                if (cur != null) {
                    swfDownloadProgress = cur.copy(
                        downloadedBytes = e.downloadedBytes,
                        speedBytesPerSec = 0L,
                        paused = true,
                        statusText = "已暂停（已保留断点，随时点继续）",
                    )
                }
                appendLog("[玩家自制SWF] 已暂停下载（断点 ${e.downloadedBytes / 1024} KB）")
                snackMessage = "已暂停下载，可随时点「继续」断点续传"
            } catch (_: CommunitySwfRepository.DownloadCancelledException) {
                swfDownloadProgress = null
                swfDlQueueItems = emptyList()
                appendLog("[玩家自制SWF] 用户已取消下载")
                snackMessage = "已取消 SWF 下载"
            } catch (e: Throwable) {
                if (swfDlCancelFlag.get()) {
                    swfDownloadProgress = null
                    swfDlQueueItems = emptyList()
                } else if (swfDlPauseFlag.get()) {
                    val cur = swfDownloadProgress
                    if (cur != null) {
                        swfDownloadProgress = cur.copy(
                            speedBytesPerSec = 0L,
                            paused = true,
                            statusText = "已暂停（可点击继续重试）",
                        )
                    }
                } else {
                    val msg = e.message ?: e.javaClass.simpleName
                    val cur = swfDownloadProgress
                    if (cur != null) {
                        swfDownloadProgress = cur.copy(
                            speedBytesPerSec = 0L,
                            paused = true,
                            statusText = "下载中断：$msg（点继续重试）",
                        )
                    }
                    appendLog("[玩家自制SWF] 下载失败：$msg")
                    snackMessage = "下载失败：$msg"
                }
            }
        }
    }

    fun pauseCommunitySwfDownload() {
        val cur = swfDownloadProgress ?: return
        if (cur.paused) return
        swfDlPauseFlag.set(true)
        swfDownloadProgress = cur.copy(
            speedBytesPerSec = 0L,
            paused = true,
            statusText = "正在暂停并保存断点...",
        )
        viewModelScope.launch(Dispatchers.IO) {
            try {
                swfDlConnRef.get()?.disconnect()
            } catch (_: Throwable) {
            }
        }
    }

    fun resumeCommunitySwfDownload() {
        val items = swfDlQueueItems
        if (items.isEmpty()) {
            swfDownloadProgress = null
            return
        }
        val ctx = getApplication<Application>()
        val snap = communitySnapshot
        val remaining = items.filter { it ->
            val fresh = snap?.items?.firstOrNull { s -> s.id == it.id } ?: it
            !fresh.downloaded
        }.ifEmpty { items }
        startCommunitySwfDownloadQueue(remaining, sendToWorkshop = swfDlQueueSendToWorkshop)
    }

    fun cancelCommunitySwfDownload() {
        swfDlCancelFlag.set(true)
        swfDlPauseFlag.set(false)
        val toClean = swfDlQueueItems
        val ctx = getApplication<Application>()
        swfDownloadProgress = null
        swfDlQueueItems = emptyList()
        viewModelScope.launch(Dispatchers.IO) {
            try {
                swfDlConnRef.get()?.disconnect()
            } catch (_: Throwable) {
            }
            for (it in toClean) {
                CommunitySwfRepository.clearItemPartFile(ctx, it.filename)
            }
        }
        swfDownloadJob?.cancel()
        swfDownloadJob = null
        snackMessage = "已取消下载并清理断点"
    }

    fun loadCommunityItemIntoWorkshop(item: CommunitySwfRepository.CommunitySwfItem) {
        if (!item.downloaded || item.localSwfPath.isEmpty()) {
            downloadCommunitySwf(item, sendToWorkshop = true)
            return
        }
        runTask("正在解析「${item.title}」SWF 动作与部件...") {
            val f = File(item.localSwfPath)
            inspectSwfFileInternal(
                file = f,
                sourceMode = "community",
                sourcePid = item.targetPid,
                sourceCommunityId = item.id,
                preferredZoom = item.recommendedZoom.toFloat(),
            )
            withContext(Dispatchers.Main) {
                selectedMainTab = 3
                selectedWorkshopSubTab = 2
            }
            "已载入「${item.title}」至 SWF 转换工坊！"
        }
    }

    fun deleteCommunitySwfCache(itemId: String, title: String) {
        runTask("正在清理「$title」缓存...") {
            val ctx = getApplication<Application>()
            CommunitySwfRepository.deleteItemCache(ctx, itemId)
            communitySnapshot = CommunitySwfRepository.loadCatalog(ctx, refreshRemote = false)
            "已删除「$title」本地 SWF 缓存"
        }
    }

    fun fetchOfficialSwfAndLoad(rawPid: String, isSkin: Boolean = false, preset8k: Boolean = false) {
        val cleaned = rawPid.trim().removePrefix("#").trim()
        if (cleaned.isEmpty()) {
            snackMessage = "请输入精灵或皮肤序号"
            return
        }
        runTask("正在直连淘米官服拉取 #$cleaned.swf...") {
            val ctx = getApplication<Application>()
            val file = SwfBundleCompiler.downloadOfficialSwf(ctx, cleaned, isSkin = isSkin) { appendLog(it) }
            val normPid = file.nameWithoutExtension
            inspectSwfFileInternal(
                file = file,
                sourceMode = "official",
                sourcePid = normPid,
                sourceCommunityId = "",
                preferredZoom = if (preset8k) 2.0f else 1.5f,
            )
            withContext(Dispatchers.Main) {
                selectedMainTab = 3
                selectedWorkshopSubTab = 2
            }
            "已从官服 F 端拉取并解析 #$normPid.swf！"
        }
    }

    fun importLocalSwfUri(uri: Uri, displayName: String) {
        runTask("正在读取并解析本地 .swf 文件...") {
            val ctx = getApplication<Application>()
            val bytes = ctx.contentResolver.openInputStream(uri)?.use { it.readBytes() }
                ?: throw IllegalArgumentException("无法读取所选 .swf 文件")
            val dir = File(ctx.filesDir, "swf_imported").apply { mkdirs() }
            val safeName = SwfBundleCompiler.safeFilenameStem(displayName.substringBeforeLast('.')) + ".swf"
            val dst = File(dir, safeName)
            dst.writeBytes(bytes)
            inspectSwfFileInternal(
                file = dst,
                sourceMode = "local",
                sourcePid = "",
                sourceCommunityId = "",
                preferredZoom = 1.5f,
            )
            "已载入并解析 $safeName（${currentSwfInspect?.sequences?.size ?: 0} 个动作）！"
        }
    }

    private fun inspectSwfFileInternal(
        file: File,
        sourceMode: String,
        sourcePid: String,
        sourceCommunityId: String,
        preferredZoom: Float,
    ) {
        val raw = file.readBytes()
        val res = SwfParser.inspectSwf(raw, file.name, sourceMode = sourceMode)
        currentSwfFile = file
        currentSwfInspect = res
        swfSourceMode = sourceMode
        swfSourcePid = sourcePid
        swfSourceCommunityId = sourceCommunityId
        swfPreferredZoom = preferredZoom
    }

    fun cancelSwfCompile() {
        swfCancelFlag.set(true)
        busyMessage = "正在取消 SWF 转换任务..."
    }

    fun compileCurrentSwf(options: SwfBundleCompiler.CompileOptions) {
        val file = currentSwfFile
        if (file == null || !file.isFile) {
            snackMessage = "请先从官服拉取、云端展厅或手机文件载入一个 .swf！"
            return
        }
        if (isBusy) return
        swfCancelFlag.set(false)
        swfCompileProgress = 2 to "正在初始化原生 Skia 矢量编译..."
        viewModelScope.launch {
            isBusy = true
            busyMessage = "正在编译 ${file.name}..."
            try {
                val ctx = getApplication<Application>()
                val item = withContext(Dispatchers.IO) {
                    SwfBundleCompiler.compileSwfToBundle(
                        context = ctx,
                        engine = engine,
                        swfFile = file,
                        options = options,
                        cancelFlag = swfCancelFlag,
                        onProgress = { pct, msg ->
                            viewModelScope.launch(Dispatchers.Main) {
                                swfCompileProgress = pct to msg
                                busyMessage = msg
                            }
                        },
                        log = { appendLog(it) },
                    )
                }
                withContext(Dispatchers.IO) {
                    compiledSwfBundles = SwfBundleCompiler.listCompiledBundles(ctx)
                    communitySnapshot = CommunitySwfRepository.loadCatalog(ctx, refreshRemote = false)
                }
                snackMessage = "转换完成！已生成 ${item.bundleFilename}（${item.atlasSize}px · ${item.tileCount} 贴片 · ${item.elapsedSec}s）"
            } catch (e: Throwable) {
                val err = e.message ?: e.javaClass.simpleName
                appendLog("[SWF转换] 失败/中断：$err")
                snackMessage = "转换中断：$err"
            } finally {
                swfCompileProgress = null
                isBusy = false
                busyMessage = ""
            }
        }
    }

    fun deleteCompiledSwfBundle(bundleFilename: String) {
        runTask("正在删除成品模型包...") {
            val ctx = getApplication<Application>()
            SwfBundleCompiler.deleteCompiledBundle(ctx, bundleFilename)
            compiledSwfBundles = SwfBundleCompiler.listCompiledBundles(ctx)
            communitySnapshot = CommunitySwfRepository.loadCatalog(ctx, refreshRemote = false)
            "已删除 $bundleFilename"
        }
    }

    fun installCompiledSwfToPet(
        item: SwfBundleCompiler.CompiledBundleItem,
        targetPidsRaw: String,
        syncHead: Boolean,
        customHeadBitmap: Bitmap? = null,
    ) {
        val targets = try {
            AndroidSkinEngine.parsePetIdList(targetPidsRaw.replace("#", ""))
        } catch (e: Throwable) {
            snackMessage = e.message ?: "目标精灵序号格式不正确"
            return
        }
        if (targets.isEmpty()) {
            snackMessage = "请选择要装入的目标精灵或皮肤"
            return
        }
        val headCopy = customHeadBitmap?.let {
            if (!it.isRecycled) it.copy(Bitmap.Config.ARGB_8888, false) else null
        }
        runTask("正在将「${item.name}」装入 ${if (targets.size > 1) "${targets.size} 只精灵" else "#${targets.first()}"}...") {
            try {
                val headFile = if (item.headPath.isNotEmpty()) File(item.headPath) else null
                var ok = 0
                val fails = ArrayList<String>()
                var lastMsg = ""
                for ((idx, t) in targets.withIndex()) {
                    if (targets.size > 1) {
                        withContext(Dispatchers.Main) {
                            busyMessage = "正在装入「${item.name}」(${idx + 1}/${targets.size}) -> #$t..."
                        }
                    }
                    try {
                        lastMsg = engine.installCustomModelBundle(
                            targetPid = t,
                            bundleFile = File(item.bundlePath),
                            skinLabel = item.name,
                            syncHead = syncHead,
                            headPngFile = headFile,
                            customHeadBitmap = headCopy,
                            log = { appendLog(it) },
                        )
                        ok++
                    } catch (e: Throwable) {
                        fails.add("#$t(${e.message})")
                        appendLog("[SWF装入] #$t 失败：${e.message}")
                    }
                }
                refreshLiveStateLocked()
                when {
                    targets.size == 1 && ok == 1 -> lastMsg
                    fails.isEmpty() -> "已成功将「${item.name}」批量装入全部 $ok 只精灵，重启游戏生效！"
                    ok > 0 -> "已装入 $ok / ${targets.size} 只精灵，部分跳过：${fails.take(2).joinToString("；")}"
                    else -> throw IllegalStateException(fails.firstOrNull() ?: "装入失败")
                }
            } finally {
                headCopy?.recycle()
            }
        }
    }

    fun installCommunityCompiledToPet(item: CommunitySwfRepository.CommunitySwfItem) {
        val cb = compiledSwfBundles.firstOrNull { it.bundleFilename == item.compiledBundle }
        if (cb == null) {
            loadCommunityItemIntoWorkshop(item)
            return
        }
        val t = item.targetPid.ifEmpty {
            snackMessage = "该模型尚未设置默认适配序号，请在 SWF 工坊装入窗口指定目标"
            return
        }
        installCompiledSwfToPet(cb, t, syncHead = true)
    }

    fun loadLocalBundleAnimation(bundleFile: File, title: String): PetAnimationEngine.LoadedPetAnimation =
        engine.loadLocalBundleAnimation(bundleFile, title)

    fun jumpToCatalogPet(pid: String) {
        pendingCatalogSearch = pid
        selectedMainTab = 0
    }

    // ------------------------------------------------------------------
    // Somua / AutoCard / LittleHero Actions (Android v1.4.0)
    // ------------------------------------------------------------------
    fun ensureSumoCatalogLoaded(force: Boolean = false) {
        if (!gameValid) return
        if (!force && sumoCatalog.isNotEmpty()) return
        runTask("正在读取苏摩小屋图鉴...") {
            val t0 = System.currentTimeMillis()
            sumoCatalog = modesEngine.loadSumoCatalog()
            sumoVault = modesEngine.loadSumoDiyVault()
            val ms = System.currentTimeMillis() - t0
            appendLog("[性能] 苏摩小屋图鉴载入完成：${sumoCatalog.size} 项 (${ms} ms)")
            "已载入 ${sumoCatalog.size} 项苏摩资源"
        }
    }

    fun ensureMasterSomuaLoaded(force: Boolean = false) {
        if (!gameValid) return
        if (!force && masterSomuaMeta != null) return
        runTask("正在解析苏摩 68 只总骨架（若未缓存将自动从官服拉取）...") {
            masterSomuaMeta = modesEngine.loadMasterSomuaMeta { appendLog(it) }
            sumoVault = modesEngine.loadSumoDiyVault()
            "已载入 ${masterSomuaMeta?.somuas?.size ?: 0} 只总骨架苏摩（9 部件解耦）"
        }
    }

    fun ensureSumoDialoguesLoaded(force: Boolean = false) {
        if (!gameValid) return
        if (!force && sumoDialogues != null) return
        runTask("正在读取苏摩随机台词表...") {
            sumoDialogues = modesEngine.loadSumoDialogues()
            "已载入 ${sumoDialogues?.actions?.size ?: 0} 条随机台词与 ${sumoDialogues?.stories?.size ?: 0} 条故事"
        }
    }

    fun ensureAutocardLoaded(force: Boolean = false) {
        if (!gameValid) return
        if (!force && autocardCatalog != null) return
        runTask("正在读取群星牌全系图鉴...") {
            val t0 = System.currentTimeMillis()
            val c = modesEngine.loadAutocardCatalog()
            autocardCatalog = c
            lhDossier = modesEngine.loadLittleHeroDossier(c)
            val ms = System.currentTimeMillis() - t0
            appendLog("[性能] 群星牌全系图鉴载入完成 (${ms} ms)：${c.scenes.size} 棋盘 · ${c.players.size} 小小精灵 · ${c.cards.size} 卡牌 · ${c.roles.size} 英雄")
            "已载入群星牌：${c.scenes.size} 棋盘 · ${c.players.size} 小小精灵 · ${c.cards.size} 卡牌 · ${c.roles.size} 英雄"
        }
    }

    fun peekModePreviewBitmap(kind: String, itemId: String): Bitmap? =
        modesEngine.peekModePreviewBitmap(kind, itemId)

    fun peekStylePreviewBitmap(kind: String, itemId: String): Bitmap? =
        modesEngine.peekStylePreviewBitmap(kind, itemId)

    suspend fun loadModePreviewBitmap(kind: String, itemId: String, allowCdnPull: Boolean = true): Bitmap? =
        withContext(Dispatchers.IO) { modesEngine.getModePreviewBitmap(kind, itemId, allowCdnPull) }

    fun openTuanziStickerPreview(key: String, title: String) {
        runTask("正在加载「$title」Spine 动画与表情包舞台...") {
            val payload = modesEngine.loadTuanziSpineForPreview(key, title) { appendLog(it) }
            activeStickerPreview = payload to false
            "已打开「$title」实时预览"
        }
    }

    fun openMasterSomuaStickerPreview(title: String, parts: Map<String, String>) {
        runTask("正在加载混血团子「$title」Spine 动画与表情包舞台...") {
            val payload = modesEngine.loadMasterSomuaForPreview(title, parts) { appendLog(it) }
            activeStickerPreview = payload to true
            "已打开「$title」混血实时预览"
        }
    }

    fun openCharacterStickerPreview(kind: String, key: String, title: String) {
        runTask("正在加载「$title」Spine 动作与表情包舞台...") {
            val payload = modesEngine.loadCharacterSpineForPreview(kind, key, title) { appendLog(it) }
            activeStickerPreview = payload to false
            "已打开「$title」动作预览与表情包导出"
        }
    }

    fun swapSumoTuanzi(target: ModesEngine.SumoCatalogItem, source: ModesEngine.SumoCatalogItem, syncPortrait: Boolean) {
        runTask("正在替换苏摩「${target.name}」→「${source.name}」...") {
            val msg = modesEngine.swapSumoTuanzi(target.key, source.key, target.name, source.name, syncPortrait) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun injectSumoPortraitUri(item: ModesEngine.SumoCatalogItem, uri: Uri) {
        runTask("正在写入「${item.name}」自定义大作战立绘...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法解码所选图片")
            val msg = try {
                modesEngine.injectSumoPortrait(item.portraitId, item.name, bmp) { appendLog(it) }
            } finally {
                bmp.recycle()
            }
            refreshLiveStateLocked()
            msg
        }
    }

    fun applySumoDiy(targetId: String, targetName: String, parts: Map<String, String>) {
        runTask("正在将 9 部件混血 DIY 写入苏摩「$targetName」...") {
            val msg = modesEngine.applySumoDiy(targetId, targetName, parts) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun saveSumoDiyPreset(name: String, parts: Map<String, String>, note: String = "") {
        val item = modesEngine.saveSumoDiyPreset(name, parts, note)
        sumoVault = modesEngine.loadSumoDiyVault()
        snackMessage = "已保存预设「${item.name}」到本地方案库"
    }

    fun deleteSumoDiyPreset(id: String) {
        modesEngine.deleteSumoDiyPreset(id)
        sumoVault = modesEngine.loadSumoDiyVault()
        snackMessage = "已删除预设"
    }

    fun importSumoDiyShareCode(rawJson: String) {
        try {
            val item = modesEngine.importSumoDiyShareCode(rawJson)
            sumoVault = modesEngine.loadSumoDiyVault()
            snackMessage = "已导入分享码预设「${item.name}」"
        } catch (e: Throwable) {
            snackMessage = "导入失败：${e.message}"
        }
    }

    fun saveSumoDialogues(actions: List<ModesTables.DangoActionRow>, stories: List<ModesTables.DangoStoryRow>) {
        runTask("正在写入苏摩自定义台词至 ConfigPackage...") {
            val msg = modesEngine.saveSumoDialogues(actions, stories) { appendLog(it) }
            sumoDialogues = modesEngine.loadSumoDialogues()
            refreshLiveStateLocked()
            msg
        }
    }

    fun swapAutocardScene(target: ModesEngine.AutocardSceneItem, source: ModesEngine.AutocardSceneItem, syncBg: Boolean) {
        runTask("正在替换群星牌棋盘「${target.name}」→「${source.name}」...") {
            val msg = modesEngine.swapAutocardScene(target.res, source.res, target.name, source.name, syncBg) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun swapAutocardPlayer(
        target: ModesEngine.AutocardPlayerItem,
        source: ModesEngine.AutocardPlayerItem,
        syncUi: Boolean,
        syncConfig: Boolean,
    ) {
        runTask("正在替换小小精灵「${target.name}」→「${source.name}」...") {
            val msg = modesEngine.swapAutocardPlayer(
                target.id, target.res, target.name, source.id, source.res, source.name, syncUi, syncConfig
            ) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun swapAutocardCard(target: ModesEngine.AutocardCardItem, source: ModesEngine.AutocardCardItem) {
        runTask("正在替换卡面「${target.name}」→「${source.name}」...") {
            val msg = modesEngine.swapAutocardCard(target.cardRes, target.name, source.cardRes, source.name) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun injectAutocardCardUri(target: ModesEngine.AutocardCardItem, uri: Uri) {
        runTask("正在写入「${target.name}」自定义卡面（ASTC 编码中）...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法解码所选图片")
            val msg = try {
                modesEngine.injectAutocardCard(target.cardRes, target.name, bmp) { appendLog(it) }
            } finally {
                bmp.recycle()
            }
            refreshLiveStateLocked()
            msg
        }
    }

    fun swapAutocardRole(target: ModesEngine.AutocardRoleItem, source: ModesEngine.AutocardRoleItem, syncCard: Boolean, syncHead: Boolean) {
        runTask("正在替换群星牌英雄「${target.name}」→「${source.name}」...") {
            val msg = modesEngine.swapAutocardRole(target.id, target.name, source.id, source.name, syncCard, syncHead) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun injectAutocardRoleImageUri(role: ModesEngine.AutocardRoleItem, isHead: Boolean, uri: Uri) {
        runTask("正在写入英雄「${role.name}」自定义${if (isHead) "头像" else "卡面"}...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法解码所选图片")
            val msg = try {
                modesEngine.injectAutocardRoleImage(role.id, role.name, isHead, bmp) { appendLog(it) }
            } finally {
                bmp.recycle()
            }
            refreshLiveStateLocked()
            msg
        }
    }

    fun injectLittleHeroUiSlotUri(player: ModesEngine.AutocardPlayerItem, slot: ModesTables.LhUiSlotSpec, uri: Uri) {
        runTask("正在替换「${player.name}」${slot.label}...") {
            val bmp = decodeBitmapFromUri(uri) ?: throw IllegalArgumentException("无法解码所选图片")
            val msg = try {
                modesEngine.injectLittleHeroUiSlot(player.id, player.name, slot.prefix, slot.label, bmp) { appendLog(it) }
            } finally {
                bmp.recycle()
            }
            refreshLiveStateLocked()
            msg
        }
    }

    suspend fun extractAutocardVideoFile(clipName: String): File =
        withContext(Dispatchers.IO) { modesEngine.extractAutocardVideoFile(clipName) { appendLog(it) } }

    fun replaceAutocardVideoUri(clipName: String, uri: Uri) {
        runTask("正在替换群星牌大招视频...") {
            val bytes = getApplication<Application>().contentResolver.openInputStream(uri)?.use { it.readBytes() }
                ?: throw IllegalArgumentException("无法读取所选视频文件")
            val msg = modesEngine.replaceAutocardVideo(clipName, bytes) { appendLog(it) }
            lhDossier = modesEngine.loadLittleHeroDossier()
            refreshLiveStateLocked()
            msg
        }
    }

    fun replaceLittleHeroAudioUri(clip: ModesEngine.LhAudioClipItem, uri: Uri) {
        runTask("正在解码音频并写入 PCM16 FSB5 语音包...") {
            val msg = modesEngine.replaceLittleHeroAudio(clip.bundleName, clip.actualClipName, uri, "${clip.actualClipName}") { appendLog(it) }
            lhDossier = modesEngine.loadLittleHeroDossier()
            refreshLiveStateLocked()
            msg
        }
    }

    fun applyLittleHeroDiy(
        target: ModesEngine.AutocardPlayerItem,
        model: ModesEngine.AutocardPlayerItem,
        shell: ModesEngine.AutocardPlayerItem,
        cvSourceId: String,
        videoClip: String,
        syncUi: Boolean,
    ) {
        runTask("正在组装顶配小小精灵「${target.name}」...") {
            val msg = modesEngine.applyLittleHeroDiy(
                target.id, target.res, target.name,
                model.id, model.res, model.name,
                shell.id, shell.res, shell.name,
                cvSourceId, videoClip, syncUi,
            ) { appendLog(it) }
            lhDossier = modesEngine.loadLittleHeroDossier()
            refreshLiveStateLocked()
            msg
        }
    }

    fun restoreModeRecord(recordId: String) {
        runTask("正在撤销该条苏摩 / 群星牌修改...") {
            val msg = modesEngine.restoreModeRecord(recordId) { appendLog(it) }
            lhDossier = try { modesEngine.loadLittleHeroDossier() } catch (_: Throwable) { lhDossier }
            refreshLiveStateLocked()
            msg
        }
    }

    fun restoreAllModes() {
        runTask("正在一键还原全部苏摩 / 群星牌修改...") {
            val msg = modesEngine.restoreAllModes { appendLog(it) }
            lhDossier = try { modesEngine.loadLittleHeroDossier() } catch (_: Throwable) { lhDossier }
            refreshLiveStateLocked()
            msg
        }
    }

    fun setBattleVideoAudio(enabled: Boolean) {
        runTask(if (enabled) "正在开启战斗视频直出声音..." else "正在还原战斗视频为官方静音...") {
            val msg = engine.setBattleVideoAudioEnabled(enabled) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    suspend fun loadPetSkills(pid: String): AndroidSkinEngine.PetSkillProfile? =
        withContext(Dispatchers.IO) {
            try {
                engine.listPetSkills(pid)
            } catch (_: Throwable) {
                null
            }
        }

    fun bindPetSkillVideoFromUri(
        targetPid: String,
        skillId: Int,
        mp4Uri: Uri,
        sourceSeqMode: String = "__hit_tail__:auto",
        enableAudio: Boolean = true,
        sourceLabel: String = "自定义MP4大招",
    ) {
        runTask("正在为 #$targetPid 绑定高清 MP4 技能大招...") {
            val mp4Bytes = getApplication<Application>().contentResolver.openInputStream(mp4Uri)?.use { it.readBytes() }
                ?: throw IllegalStateException("无法读取所选 MP4 文件")
            val msg = engine.installPetSkillVideo(
                targetPid = targetPid,
                skillId = skillId,
                mp4Bytes = mp4Bytes,
                sourceSeqMode = sourceSeqMode,
                enableAudio = enableAudio,
                sourceLabel = sourceLabel,
            ) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun downloadSeerPlanVideo(
        item: SeerPlanRepository.SeerPlanItem,
        onReady: (SeerPlanRepository.SeerPlanItem) -> Unit = {},
    ) {
        if (seerPlanDlJob?.isActive == true) {
            snackMessage = "已有大招视频正在下载中，请稍候..."
            return
        }
        seerPlanDlCancelFlag.set(false)
        seerPlanDlJob = viewModelScope.launch {
            try {
                val (file, nodeLabel) = withContext(Dispatchers.IO) {
                    SeerPlanRepository.downloadVideo(
                        context = getApplication(),
                        item = item,
                        cancelFlag = seerPlanDlCancelFlag,
                        onProgress = { p ->
                            viewModelScope.launch(Dispatchers.Main) { seerPlanDlProgress = p }
                        },
                    )
                }
                val updatedList = withContext(Dispatchers.IO) {
                    SeerPlanRepository.loadCatalog(getApplication()).second
                }
                seerPlanItems = updatedList
                seerPlanDlProgress = null
                appendLog("[赛计云端] 已下载「${item.title}」(${file.length() / 1024} KB，节点：$nodeLabel)")
                snackMessage = "✅ 「${item.title}」下载完成（$nodeLabel）"
                val fresh = updatedList.firstOrNull { it.id == item.id }
                    ?: item.copy(downloaded = true, localFilePath = file.absolutePath)
                onReady(fresh)
            } catch (t: Throwable) {
                seerPlanDlProgress = null
                val msg = t.message ?: t.javaClass.simpleName
                if (seerPlanDlCancelFlag.get()) {
                    snackMessage = "已取消下载"
                } else {
                    appendLog("[赛计云端] 下载失败：$msg")
                    snackMessage = "云端下载失败：$msg"
                }
            }
        }
    }

    fun cancelSeerPlanDownload() {
        seerPlanDlCancelFlag.set(true)
        seerPlanDlJob?.cancel()
        seerPlanDlProgress = null
    }

    fun deleteSeerPlanCache(item: SeerPlanRepository.SeerPlanItem) {
        viewModelScope.launch {
            withContext(Dispatchers.IO) {
                SeerPlanRepository.deleteCachedVideo(getApplication(), item)
            }
            seerPlanItems = withContext(Dispatchers.IO) {
                SeerPlanRepository.loadCatalog(getApplication()).second
            }
            snackMessage = "已清理「${item.title}」本地视频缓存"
        }
    }

    fun bindSeerPlanVideoToPets(
        item: SeerPlanRepository.SeerPlanItem,
        petIdsRaw: String,
        singleSkillId: Int,
        sourceSeqMode: String = "__hit_tail__:auto",
        enableAudio: Boolean = true,
    ) {
        runTask("正在绑定赛尔计划大招「${item.title}」...") {
            val mp4File = File(item.localFilePath)
            require(mp4File.isFile) { "本地大招视频不存在，请先云端下载" }
            val mp4Bytes = mp4File.readBytes()
            val pids = AndroidSkinEngine.parsePetIdList(petIdsRaw)
            require(pids.isNotEmpty()) { "请至少选择一只目标精灵或皮肤" }
            var lastMsg = ""
            for ((idx, pid) in pids.withIndex()) {
                val sid = if (pids.size == 1 && singleSkillId > 0) singleSkillId else 0
                lastMsg = engine.installPetSkillVideo(
                    targetPid = pid,
                    skillId = sid,
                    mp4Bytes = mp4Bytes,
                    sourceSeqMode = sourceSeqMode,
                    enableAudio = enableAudio && idx == 0,
                    sourceLabel = "赛计·${item.title}",
                ) { appendLog(it) }
            }
            refreshLiveStateLocked()
            if (pids.size == 1) lastMsg else "已为 ${pids.size} 只精灵批量绑定赛计大招「${item.title}」，重启游戏生效！"
        }
    }

    fun restoreOfficialHead(targetPid: String) {
        runTask("正在从官服拉取纯净原版恢复 #$targetPid 头像...") {
            val msg = engine.restoreOfficialHeadFromCdn(targetPid) { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun repairAllHeadBundles() {
        runTask("正在联网比对并修复全部偏离官方的头像合包...") {
            val msg = engine.repairAllHeadBundlesFromCdn { appendLog(it) }
            refreshLiveStateLocked()
            msg
        }
    }

    fun setAutoCheckUpdateEnabled(enabled: Boolean) {
        autoCheckUpdate = enabled
        prefs.edit().putBoolean("auto_check_update", enabled).apply()
        snackMessage = if (enabled) "已开启启动时静默检测新版本" else "已关闭启动时自动检测更新（仍可随时手动检查）"
    }

    fun checkForAppUpdate(silent: Boolean = false) {
        if (updateChecking) return
        viewModelScope.launch {
            updateChecking = true
            try {
                val res = withContext(Dispatchers.IO) {
                    AppUpdater.checkForUpdate(BuildConfig.VERSION_NAME)
                }
                updateInfo = res
                if (res.ok && res.hasUpdate) {
                    appendLog("[更新检测] 发现安卓新版本 v${res.latestVersion}（当前 v${res.currentVersion}，节点：${res.sourceLabel}），可在公告或「管理 → 权限设置」按需下载")
                    if (updateNotifiedVersion != res.latestVersion) {
                        updateNotifiedVersion = res.latestVersion
                        snackMessage = "✨ 发现新版本 v${res.latestVersion}，可在公告或「管理 → 权限设置」按需下载"
                    }
                } else if (!silent) {
                    if (res.ok) {
                        appendLog("[更新检测] 当前已是最新版本 v${res.currentVersion}（节点：${res.sourceLabel}）")
                        snackMessage = "当前已是最新版本 v${res.currentVersion}"
                    } else {
                        appendLog("[更新检测] ${res.error}")
                        snackMessage = res.error.ifBlank { "检查更新失败" }
                    }
                }
            } catch (t: Throwable) {
                if (!silent) {
                    val err = t.message ?: t.javaClass.simpleName
                    appendLog("[更新检测] $err")
                    snackMessage = "检查更新失败：$err"
                }
            } finally {
                updateChecking = false
            }
        }
    }

    fun startAppUpdateDownload() {
        val info = updateInfo
        if (info == null || !info.ok || info.downloadMirrors.isEmpty()) {
            snackMessage = "请先点击「立即检查更新」"
            return
        }
        if (updateDownloadJob?.isActive == true) return
        updateDlCancelFlag.set(false)
        updateDownloadJob = viewModelScope.launch {
            try {
                val (apkFile, shaOk) = withContext(Dispatchers.IO) {
                    AppUpdater.downloadApk(
                        context = getApplication(),
                        info = info,
                        cancelFlag = updateDlCancelFlag,
                        onProgress = { prog ->
                            viewModelScope.launch(Dispatchers.Main) {
                                updateDownloadProgress = prog
                            }
                        },
                    )
                }
                appendLog("[在线更新] 新版 APK v${info.latestVersion} 下载完成：${apkFile.name}${if (shaOk) " (SHA-256 校验通过)" else ""}")
                snackMessage = "✅ 新版 APK 已下载完成，点击「安装新版 APK」即可更新"
            } catch (t: Throwable) {
                val cancelled = updateDlCancelFlag.get()
                val msg = t.message ?: t.javaClass.simpleName
                updateDownloadProgress = AppUpdater.DownloadProgress(
                    state = if (cancelled) "cancelled" else "error",
                    version = info.latestVersion,
                    error = if (cancelled) "已取消下载" else msg,
                )
                if (cancelled) {
                    snackMessage = "已取消更新下载"
                } else {
                    appendLog("[在线更新] 下载失败：$msg")
                    snackMessage = "下载失败，可改用「浏览器国内直连下载」"
                }
            }
        }
    }

    fun cancelAppUpdateDownload() {
        updateDlCancelFlag.set(true)
        updateDownloadJob?.cancel()
        updateDownloadProgress = AppUpdater.DownloadProgress(state = "cancelled", error = "已取消下载")
    }

    fun showSnack(msg: String) {
        snackMessage = msg
    }

    // ------------------------------------------------------------------
    // v1.7.0 Style, Mintmark, Profile Dynamic Spine, Battle Scene & Lobby/BGM Actions
    // ------------------------------------------------------------------
    fun loadStyleStudio(force: Boolean = false) {
        if (!gameValid) return
        if (!force && styleSnapshot != null) return
        if (styleLoading) return
        viewModelScope.launch {
            styleLoading = true
            try {
                val snap = withContext(Dispatchers.IO) { modesEngine.loadStyleStudioSnapshot() }
                styleSnapshot = snap
            } catch (e: Throwable) {
                appendLog("[界面装扮] 加载失败：${e.message}")
            } finally {
                styleLoading = false
            }
        }
    }

    private suspend fun refreshStyleAndModesAfterWrite() {
        val snap = runCatching { modesEngine.loadStyleStudioSnapshot() }.getOrNull()
        val am = modesEngine.loadActiveModes()
        val ml = runCatching { modesEngine.inspectLiveStatus() }.getOrElse { emptyMap() }
        withContext(Dispatchers.Main) {
            if (snap != null) styleSnapshot = snap
            activeModes = am
            modeLiveStatusMap = ml
        }
    }

    fun setMintmarkRarity(
        item: ModesEngine.MintmarkUiItem,
        targetRarity: Int,
        syncSameName: Boolean,
    ) = runTask("正在修改「${item.name}」刻印品质...") {
        val msg = modesEngine.setMintmarkRarity(
            markId = item.id,
            markName = item.name,
            targetRarity = targetRarity,
            sameNameIds = item.sameNameIds,
            syncSameName = syncSameName,
            log = ::appendLog,
        )
        refreshStyleAndModesAfterWrite()
        msg
    }

    fun replaceMintmarkIcon(
        item: ModesEngine.MintmarkUiItem,
        syncSameName: Boolean,
        croppedBitmap: Bitmap,
    ) = runTask("正在编码并写入「${item.name}」刻印贴图...") {
        try {
            val msg = modesEngine.replaceMintmarkIcon(
                markId = item.id,
                markName = item.name,
                sameNameIds = item.sameNameIds,
                syncSameName = syncSameName,
                bitmap = croppedBitmap,
                log = ::appendLog,
            )
            refreshStyleAndModesAfterWrite()
            msg
        } finally {
            if (!croppedBitmap.isRecycled) croppedBitmap.recycle()
        }
    }

    fun swapMintmarkIconOfficial(
        target: ModesEngine.MintmarkUiItem,
        source: ModesEngine.MintmarkUiItem,
        syncSameName: Boolean,
    ) = runTask("正在将「${target.name}」贴图互换为「${source.name}」...") {
        val msg = modesEngine.swapMintmarkIconOfficial(
            targetId = target.id,
            targetName = target.name,
            targetSameNameIds = target.sameNameIds,
            syncSameName = syncSameName,
            sourceId = source.id,
            sourceName = source.name,
            log = ::appendLog,
        )
        refreshStyleAndModesAfterWrite()
        msg
    }

    fun replaceMintmarkQualityFrame(
        spec: com.minakami.seerskin.core.StyleTables.QualityFrameSpec,
        croppedBitmap: Bitmap,
    ) = runTask("正在写入「${spec.label}」...") {
        try {
            val msg = modesEngine.replaceMintmarkQualityFrame(
                spriteName = spec.sprite,
                label = spec.label,
                bitmap = croppedBitmap,
                log = ::appendLog,
            )
            refreshStyleAndModesAfterWrite()
            msg
        } finally {
            if (!croppedBitmap.isRecycled) croppedBitmap.recycle()
        }
    }

    fun bindProfileDynamicSpine(
        item: ModesEngine.ProfileUiItem,
        opt: com.minakami.seerskin.core.StyleTables.DynamicSpineOption,
    ) = runTask("正在将「${item.name}」升级为官方动态 Spine...") {
        val msg = modesEngine.bindProfileDynamicSpine(
            category = item.category,
            iconId = item.iconId,
            itemName = item.name,
            targetSpineKey = opt.spineKey,
            targetSpineLabel = opt.displayName,
            log = ::appendLog,
        )
        refreshStyleAndModesAfterWrite()
        msg
    }

    fun replaceProfileItemImage(
        item: ModesEngine.ProfileUiItem,
        croppedBitmap: Bitmap,
    ) = runTask("正在编码并写入「${item.name}」自定义图片...") {
        try {
            val msg = modesEngine.replaceProfileItemImage(
                category = item.category,
                iconId = item.iconId,
                itemName = item.name,
                bitmap = croppedBitmap,
                log = ::appendLog,
            )
            refreshStyleAndModesAfterWrite()
            msg
        } finally {
            if (!croppedBitmap.isRecycled) croppedBitmap.recycle()
        }
    }

    fun replaceBattleSceneBg(croppedBitmap: Bitmap, label: String = "相册壁纸") =
        runTask("正在封装 1920×1080 壁纸并写入 Scene_SC_PVE 战斗场景...") {
            try {
                val msg = modesEngine.replaceBattleSceneBg(
                    bitmap = croppedBitmap,
                    label = label,
                    log = ::appendLog,
                )
                refreshStyleAndModesAfterWrite()
                msg
            } finally {
                if (!croppedBitmap.isRecycled) croppedBitmap.recycle()
            }
        }

    fun replaceLobbyBgWallpaper(slotId: String, croppedBitmap: Bitmap) =
        runTask("正在写入主页自定义高清壁纸...") {
            try {
                val msg = modesEngine.replaceLobbyBgWallpaper(
                    slotId = slotId,
                    bitmap = croppedBitmap,
                    log = ::appendLog,
                )
                refreshStyleAndModesAfterWrite()
                msg
            } finally {
                if (!croppedBitmap.isRecycled) croppedBitmap.recycle()
            }
        }

    fun swapLobbyBgOfficial(targetSlotId: String, sourceSlotId: String, syncBgm: Boolean) =
        runTask("正在切换主页官方动态背景...") {
            val msg = modesEngine.swapLobbyBgOfficial(
                targetSlotId = targetSlotId,
                sourceSlotId = sourceSlotId,
                syncBgm = syncBgm,
                log = ::appendLog,
            )
            refreshStyleAndModesAfterWrite()
            msg
        }

    fun replaceGameBgm(bundleName: String, title: String, audioUri: Uri) =
        runTask("正在转码并替换游戏 BGM「$title」...") {
            val msg = modesEngine.replaceGameBgmFromUri(
                bundleName = bundleName,
                title = title,
                audioUri = audioUri,
                log = ::appendLog,
            )
            refreshStyleAndModesAfterWrite()
            msg
        }

    fun restoreStyleRecord(recordId: String) = runTask("正在精准还原修改...") {
        val msg = modesEngine.restoreModeRecord(recordId, log = ::appendLog)
        refreshStyleAndModesAfterWrite()
        msg
    }

    // ------------------------------------------------------------------
    // v1.8.0: Battle Result Presets/ZIP, Pet Art, Battle FX, 5-Slot Voice & Signboard
    // ------------------------------------------------------------------
    fun applyBattleResultPreset(presetId: String, label: String) =
        runTask("正在写入战斗结算版式「$label」...") {
            val msg = modesEngine.applyBattleResultPreset(presetId, log = ::appendLog)
            refreshStyleAndModesAfterWrite()
            msg
        }

    fun importAndApplyBattleResultZip(zipUri: Uri) =
        runTask("正在导入 PC 战斗结算模板包并写入游戏...") {
            val msg = modesEngine.importAndApplyBattleResultZip(zipUri, log = ::appendLog)
            refreshStyleAndModesAfterWrite()
            msg
        }

    fun replacePetArt(
        artKind: String,
        pid: String,
        petName: String,
        bundleName: String,
        croppedBitmap: Bitmap,
    ) = runTask("正在编码并写入「$petName」立绘...") {
        try {
            val msg = modesEngine.replacePetArt(artKind, pid, petName, bundleName, croppedBitmap, log = ::appendLog)
            refreshStyleAndModesAfterWrite()
            msg
        } finally {
            if (!croppedBitmap.isRecycled) croppedBitmap.recycle()
        }
    }

    fun swapPetArtOfficial(
        artKind: String,
        target: ModesEngine.PetArtItem,
        source: ModesEngine.PetArtItem,
    ) = runTask("正在将「${target.name}」立绘互换为「${source.name}」...") {
        val tb = if (artKind == "pet_half") target.halfBundle else target.bodyBundle
        val sb = if (artKind == "pet_half") source.halfBundle else source.bodyBundle
        val msg = modesEngine.swapPetArtOfficial(
            artKind, target.pid, target.name, tb, source.pid, source.name, sb, log = ::appendLog
        )
        refreshStyleAndModesAfterWrite()
        msg
    }

    fun replaceBattleFxSprite(
        item: ModesEngine.BattleFxItem,
        croppedBitmap: Bitmap,
    ) = runTask("正在写入战斗图标「${item.title}」...") {
        try {
            val msg = modesEngine.replaceBattleFxSprite(
                item.kind, item.bundleName, item.spriteName, item.title, croppedBitmap, log = ::appendLog
            )
            refreshStyleAndModesAfterWrite()
            msg
        } finally {
            if (!croppedBitmap.isRecycled) croppedBitmap.recycle()
        }
    }

    fun applySignboardVoice(
        petId: Int,
        petName: String,
        bubbleText: String,
        audioUri: Uri?,
    ) = runTask("正在写入「$petName」主界面看板台词与语音...") {
        val msg = modesEngine.applySignboardVoiceFromUri(petId, petName, bubbleText, audioUri, log = ::appendLog)
        refreshStyleAndModesAfterWrite()
        msg
    }

    fun applyPetEntranceVoice(
        petId: Int,
        petName: String,
        audioUri: Uri,
        battleOnlyGate: Boolean,
    ) = runTask("正在转码并注入「$petName」登场语音...") {
        val msg = modesEngine.applyPetEntranceVoiceFromUri(petId, petName, audioUri, battleOnlyGate, log = ::appendLog)
        refreshStyleAndModesAfterWrite()
        msg
    }

    fun applyPetSkillVoice(
        petId: Int,
        petName: String,
        skillId: Int,
        skillName: String,
        audioUri: Uri,
        speedGuard: Float,
    ) = runTask("正在转码并绑定「$petName · $skillName」技能语音...") {
        val msg = modesEngine.applyPetSkillVoiceFromUri(petId, petName, skillId, skillName, audioUri, speedGuard, log = ::appendLog)
        refreshStyleAndModesAfterWrite()
        msg
    }

    fun replaceGameVideo(bundleName: String, title: String, mp4Uri: Uri) =
        runTask("正在注入动态视频「$title」...") {
            val msg = modesEngine.replaceGameVideoBundle(bundleName, title, mp4Uri, log = ::appendLog)
            refreshStyleAndModesAfterWrite()
            msg
        }

    fun applyTakeoffFastSkip() =
        runTask("正在应用登录飞船起飞 10x 极速跳过...") {
            val msg = modesEngine.applyTakeoffFastSkip(10.0, log = ::appendLog)
            refreshStyleAndModesAfterWrite()
            msg
        }

    fun exportThemePack(
        name: String,
        author: String = "",
        onReady: (File, ThemePackEngine.ThemePackSummary) -> Unit,
    ) {
        if (isBusy) return
        viewModelScope.launch {
            isBusy = true
            busyMessage = "正在打包 .seerskin 主题分享包..."
            try {
                val (file, sum) = withContext(Dispatchers.IO) {
                    themePackEngine.exportCurrentThemePack(name, author)
                }
                appendLog("[主题分享包] 已导出 ${file.name} (${file.length() / 1024} KB)")
                snackMessage = "✅ 已导出「${file.name}」，正在调起分享..."
                onReady(file, sum)
            } catch (e: Throwable) {
                snackMessage = "导出失败：${e.message}"
            } finally {
                isBusy = false
                busyMessage = ""
            }
        }
    }

    fun importThemePackFromUri(uri: Uri) =
        runTask("正在导入并应用 .seerskin 主题包...") {
            val msg = themePackEngine.importAndApplyFromUri(uri, log = ::appendLog)
            refreshStyleAndModesAfterWrite()
            msg
        }

    fun loadUpdateRadar(forceCapture: Boolean = false) {
        if (!gameValid || radarLoading) return
        radarLoading = true
        viewModelScope.launch {
            try {
                val ov = withContext(Dispatchers.IO) {
                    if (forceCapture) radarEngine.captureCurrentSnapshots(force = true)
                    radarEngine.loadOverview()
                }
                radarOverview = ov
            } catch (e: Throwable) {
                appendLog("[周更透视镜] 加载失败：${e.message}")
            } finally {
                radarLoading = false
            }
        }
    }

    fun runRadarDiff(pkg: String, oldVer: String, newVer: String) {
        if (!gameValid || radarLoading) return
        radarLoading = true
        viewModelScope.launch {
            try {
                val diff = withContext(Dispatchers.IO) {
                    radarEngine.diffVersions(pkg, oldVer, newVer)
                }
                radarDiff = diff
                snackMessage = "对比完成：新增 ${diff.addedBundleCount} 包 / 变动 ${diff.changedBundleCount} 包"
            } catch (e: Throwable) {
                snackMessage = "对比失败：${e.message}"
            } finally {
                radarLoading = false
            }
        }
    }

    // ------------------------------------------------------------------
    // v2.0.0 Profiles, Compare Slider, Batch Import, Avatar Dressup & Weekly Poster
    // ------------------------------------------------------------------
    fun refreshProfiles() {
        viewModelScope.launch {
            profileSlots = withContext(Dispatchers.IO) {
                runCatching { profileManager.listProfiles() }.getOrDefault(emptyList())
            }
        }
    }

    fun saveCurrentProfile(name: String, note: String = "", overwriteId: String? = null) =
        runTask("正在保存整装方案「$name」...") {
            val slot = profileManager.saveCurrentAsProfile(name, note, overwriteId)
            activeProfileId = slot.id
            profileSlots = profileManager.listProfiles()
            "✅ 已保存整装方案「${slot.name}」"
        }

    fun switchProfile(id: String) =
        runTask("正在切换整装方案...") {
            val msg = profileManager.switchToProfile(id) { step ->
                appendLog("[整装方案] $step")
            }
            activeProfileId = id
            runCatching { avatarDressupEngine.restoreAll { appendLog(it) } }
            refreshStyleAndModesAfterWrite()
            profileSlots = profileManager.listProfiles()
            msg
        }

    fun renameProfile(id: String, newName: String) {
        viewModelScope.launch {
            val ok = withContext(Dispatchers.IO) { profileManager.renameProfile(id, newName) }
            profileSlots = withContext(Dispatchers.IO) { profileManager.listProfiles() }
            if (ok) snackMessage = "已重命名为「$newName」"
        }
    }

    fun deleteProfile(id: String) {
        viewModelScope.launch {
            val ok = withContext(Dispatchers.IO) { profileManager.deleteProfile(id) }
            profileSlots = withContext(Dispatchers.IO) { profileManager.listProfiles() }
            if (ok) snackMessage = "已删除该整装方案"
        }
    }

    fun shareProfile(id: String) {
        val ctx = getApplication<Application>()
        val slot = profileSlots.firstOrNull { it.id == id }
        val file = profileManager.getProfileFile(id)
        if (file == null || !file.isFile) {
            snackMessage = "未找到方案文件"
            return
        }
        val ok = ProfileManager.shareProfileFile(ctx, file, "${slot?.name ?: id}.seerskin")
        if (!ok) snackMessage = "调起系统分享失败"
    }

    fun openBatchImport(category: String = BatchImportEngine.CAT_PET_TYPE) {
        batchImportCategory = category
        showBatchImportDialog = true
    }

    fun jumpToAvatarDressup(subTab: Int = 0, flyId: String? = null) {
        pendingAvatarDressupSubTab = subTab
        pendingAvatarFlyId = flyId
        selectedStyleSection = 8
        selectedWorkshopSubTab = 0
        selectedMainTab = 3
    }

    fun openPetSwapCompare(targetPid: String, targetName: String, skinLabel: String, fallbackSkinPid: String = "") {
        activeCompare = CompareDialogState(
            title = "↔️ 换肤效果对比 · #$targetPid $targetName",
            beforeLabel = "官方原版 #$targetPid",
            afterLabel = "当前外观 · $skinLabel",
            loading = true,
        )
        viewModelScope.launch {
            val (beforeBmp, afterBmp) = withContext(Dispatchers.IO) {
                engine.renderPetBeforeAfterBitmaps(targetPid, fallbackAfterPid = fallbackSkinPid, size = 512)
            }
            activeCompare = activeCompare?.copy(
                beforeBitmap = beforeBmp,
                afterBitmap = afterBmp,
                loading = false,
            )
        }
    }

    fun openBuiltinSkinCompare(sk: AndroidSkinEngine.BuiltinSkinItem) {
        activeCompare = CompareDialogState(
            title = "↔️ 作者自制皮对比 · ${sk.title}",
            beforeLabel = "官方原版 #${sk.pid} ${sk.petName}",
            afterLabel = sk.title,
            loading = true,
        )
        viewModelScope.launch {
            val ctx = getApplication<Application>()
            val (beforeBmp, afterBmp) = withContext(Dispatchers.IO) {
                val origPair = engine.renderPetBeforeAfterBitmaps(sk.pid, size = 512)
                val previewBmp = runCatching {
                    ctx.assets.open("builtin_skins/${sk.id}/preview.png").use { BitmapFactory.decodeStream(it) }
                }.getOrNull()
                origPair.first to previewBmp
            }
            activeCompare = activeCompare?.copy(
                beforeBitmap = beforeBmp,
                afterBitmap = afterBmp,
                loading = false,
            )
        }
    }

    fun dismissCompare() {
        activeCompare = null
    }

    fun generateAndShareWeeklyPoster() {
        if (posterGenerating || !gameValid) return
        posterGenerating = true
        viewModelScope.launch {
            try {
                val ctx = getApplication<Application>()
                val ov = radarOverview ?: withContext(Dispatchers.IO) { radarEngine.loadOverview() }.also { radarOverview = it }
                val file = withContext(Dispatchers.IO) {
                    weeklyDigestPoster.generatePoster(overview = ov, diff = radarDiff) { step ->
                        appendLog("[周更日报长图] $step")
                    }
                }
                appendLog("[周更日报长图] 已生成 ${file.name} (${file.length() / 1024} KB)")
                snackMessage = "✅ 已生成 1080px 周更图鉴日报，正在调起分享..."
                WeeklyDigestPoster.sharePoster(ctx, file)
            } catch (e: Throwable) {
                appendLog("[周更日报长图] 生成失败：${e.message}")
                snackMessage = "生成日报长图失败：${e.message}"
            } finally {
                posterGenerating = false
            }
        }
    }

    fun decodeBitmapFromUriPublic(uri: Uri): Bitmap? = decodeBitmapFromUri(uri)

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
