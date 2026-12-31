package com.minakami.seerskin.ui

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import android.provider.Settings
import android.widget.MediaController
import android.widget.VideoView
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.LifecycleOwner
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.minakami.seerskin.BuildConfig
import com.minakami.seerskin.core.AndroidSkinEngine
import com.minakami.seerskin.core.AppUpdater
import com.minakami.seerskin.core.SeerPlanRepository
import com.minakami.seerskin.storage.StorageBridge
import com.minakami.seerskin.storage.WirelessPairingService

@Composable
fun rememberAssetBitmap(assetPath: String): Bitmap? {
    val ctx = LocalContext.current
    return remember(assetPath) {
        try {
            ctx.assets.open(assetPath).use { BitmapFactory.decodeStream(it) }
        } catch (_: Throwable) {
            null
        }
    }
}

@Composable
private fun rememberCommunityPreviewBitmap(itemId: String, repo: String, branch: String): Bitmap? {
    val ctx = LocalContext.current
    var bmp by remember(itemId) {
        mutableStateOf(com.minakami.seerskin.core.CommunitySwfRepository.peekPreviewBitmap(ctx, itemId))
    }
    LaunchedEffect(itemId, repo, branch) {
        if (bmp == null) {
            val fetched = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                com.minakami.seerskin.core.CommunitySwfRepository.loadOrFetchPreviewBitmap(ctx, itemId, repo, branch)
            }
            if (fetched != null) bmp = fetched
        }
    }
    return bmp
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StudioMainScreen(vm: StudioViewModel) {
    val selectedTab = vm.selectedMainTab
    val snackHost = remember { SnackbarHostState() }

    LaunchedEffect(vm.snackMessage) {
        val m = vm.snackMessage
        if (m != null) {
            snackHost.showSnackbar(m, duration = SnackbarDuration.Short)
            vm.clearSnack()
        }
    }

    Scaffold(
        containerColor = BgDeep,
        snackbarHost = { SnackbarHost(snackHost) },
        topBar = {
            TopAppBar(
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = BgElev,
                    titleContentColor = TextPrimary,
                ),
                title = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        val iconBmp = rememberAssetBitmap("icon.png")
                        if (iconBmp != null) {
                            Image(
                                bitmap = iconBmp.asImageBitmap(),
                                contentDescription = "SeerSkin Studio",
                                modifier = Modifier
                                    .size(34.dp)
                                    .clip(RoundedCornerShape(8.dp)),
                            )
                            Spacer(Modifier.width(10.dp))
                        }
                        Column {
                            Text(
                                "SeerSkin Studio",
                                fontWeight = FontWeight.ExtraBold,
                                fontSize = 16.sp,
                                maxLines = 1,
                            )
                            Text(
                                "by Minakami佑栖 & 哈基米 (Gemini)",
                                fontSize = 11.sp,
                                color = TextSec,
                                maxLines = 1,
                            )
                        }
                    }
                },
                actions = {
                    val isDark = AppThemeState.isDark
                    IconButton(onClick = { vm.toggleLightDarkTheme() }) {
                        Icon(
                            imageVector = if (isDark) Icons.Default.LightMode else Icons.Default.DarkMode,
                            contentDescription = if (isDark) "切换浅色模式" else "切换深色模式",
                            tint = if (isDark) Color(0xFFFDE68A) else AccentBlue,
                        )
                    }
                    val hasAppUpd = vm.updateInfo?.let { it.ok && it.hasUpdate } == true
                    IconButton(onClick = { vm.showNoticeDialog = true }) {
                        BadgedBox(badge = {
                            if (hasAppUpd) {
                                Badge(containerColor = Color(0xFF10B981))
                            }
                        }) {
                            Icon(
                                Icons.Default.Campaign,
                                contentDescription = "公告",
                                tint = if (isDark) Color(0xFFFDE68A) else AccentAmber,
                            )
                        }
                    }
                    IconButton(onClick = { vm.refreshEnvironment(forceReloadCatalog = true) }) {
                        Icon(Icons.Default.Refresh, contentDescription = "刷新", tint = TextPrimary)
                    }
                },
            )
        },
        bottomBar = {
            NavigationBar(containerColor = BgElev) {
                NavigationBarItem(
                    selected = selectedTab == 0,
                    onClick = { vm.selectedMainTab = 0 },
                    icon = { Icon(Icons.Default.AutoAwesome, null) },
                    label = { Text("精灵", maxLines = 1, fontSize = 11.sp) },
                )
                NavigationBarItem(
                    selected = selectedTab == 1,
                    onClick = { vm.selectedMainTab = 1 },
                    icon = { Icon(Icons.Default.Face, null) },
                    label = { Text("苏摩", maxLines = 1, fontSize = 11.sp) },
                )
                NavigationBarItem(
                    selected = selectedTab == 2,
                    onClick = { vm.selectedMainTab = 2 },
                    icon = { Icon(Icons.Default.Style, null) },
                    label = { Text("群星牌", maxLines = 1, fontSize = 11.sp) },
                )
                NavigationBarItem(
                    selected = selectedTab == 3,
                    onClick = { vm.selectedMainTab = 3 },
                    icon = { Icon(Icons.Default.Palette, null) },
                    label = { Text("工坊", maxLines = 1, fontSize = 11.sp) },
                )
                NavigationBarItem(
                    selected = selectedTab == 4,
                    onClick = { vm.selectedMainTab = 4 },
                    icon = {
                        val totalActive = remember(vm.activeSwaps, vm.activeModes) {
                            vm.activeSwaps.map {
                                AndroidSkinEngine.statusKey(it.targetPid, it.kind == "pet_video")
                            }.distinct().size + vm.activeModes.size
                        }
                        val hasAppUpd = vm.updateInfo?.let { it.ok && it.hasUpdate } == true
                        BadgedBox(badge = {
                            if (hasAppUpd) {
                                Badge(containerColor = Color(0xFF10B981)) { Text("新", fontSize = 9.sp) }
                            } else if (totalActive > 0) {
                                Badge { Text("$totalActive") }
                            }
                        }) {
                            Icon(Icons.Default.Shield, null)
                        }
                    },
                    label = { Text("管理", maxLines = 1, fontSize = 11.sp) },
                )
            }
        },
    ) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            Column(Modifier.fillMaxSize()) {
                // Status strip when not authorized yet
                if (!vm.gameValid) {
                    Surface(
                        color = BgWarnBanner,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                vm.selectedManageSubTab = 1
                                vm.selectedMainTab = 4
                            },
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 9.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(Icons.Default.Warning, null, tint = AccentAmber, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(8.dp))
                            Text(
                                text = "当前权限：${vm.storageMode.label} — 点此前往「管理 → 权限设置」一键开启",
                                fontSize = 12.sp,
                                color = TextWarnBanner,
                            )
                        }
                    }
                }

                // Persistent non-blocking SWF downloader bar (real-time progress, speed, mirror, pause/resume & cancel!)
                val dlProg = vm.swfDownloadProgress
                if (dlProg != null) {
                    SwfDownloadProgressBar(
                        prog = dlProg,
                        onPause = { vm.pauseCommunitySwfDownload() },
                        onResume = { vm.resumeCommunitySwfDownload() },
                        onCancel = { vm.cancelCommunitySwfDownload() },
                    )
                }

                when (selectedTab) {
                    0 -> SwapCatalogTab(vm)
                    1 -> SumoTabScreen(vm)
                    2 -> AutocardTabScreen(vm)
                    3 -> WorkshopTab(vm)
                    4 -> ManageHubTab(vm)
                }
            }

            if (vm.isBusy) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(Color(0x99060A14)),
                    contentAlignment = Alignment.Center,
                ) {
                    Card(
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(1.dp, BorderBlue),
                        shape = RoundedCornerShape(16.dp),
                        modifier = Modifier.widthIn(min = 260.dp, max = 340.dp),
                    ) {
                        Column(
                            modifier = Modifier.padding(22.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            CircularProgressIndicator(color = AccentBlue)
                            Spacer(Modifier.height(14.dp))
                            Text(
                                vm.busyMessage.ifEmpty { "处理中，请稍候..." },
                                color = TextPrimary,
                                fontSize = 13.sp,
                            )
                            val prog = vm.specialPullProgress
                            val swfProg = vm.swfCompileProgress
                            if (prog != null && prog.second > 0) {
                                Spacer(Modifier.height(10.dp))
                                LinearProgressIndicator(
                                    progress = { (prog.first.toFloat() / prog.second.toFloat()).coerceIn(0f, 1f) },
                                    modifier = Modifier.fillMaxWidth(),
                                    color = AccentTeal,
                                )
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    "已完成 ${prog.first} / ${prog.second} 只",
                                    fontSize = 11.5.sp,
                                    color = TextSec,
                                )
                                Spacer(Modifier.height(8.dp))
                                OutlinedButton(onClick = { vm.cancelCurrentBatch() }) {
                                    Text("取消拉取", color = AccentDanger, fontSize = 12.sp)
                                }
                            } else if (swfProg != null) {
                                Spacer(Modifier.height(10.dp))
                                LinearProgressIndicator(
                                    progress = { (swfProg.first.toFloat() / 100f).coerceIn(0f, 1f) },
                                    modifier = Modifier.fillMaxWidth(),
                                    color = Color(0xFF38BDF8),
                                )
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    "进度 ${swfProg.first}%",
                                    fontSize = 11.5.sp,
                                    color = TextSec,
                                )
                                Spacer(Modifier.height(8.dp))
                                OutlinedButton(onClick = { vm.cancelSwfCompile() }) {
                                    Text("取消转换", color = AccentDanger, fontSize = 12.sp)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (vm.showNoticeDialog) {
        NoticeModalDialog(vm)
    }

    if (vm.showSpecialPullPrompt) {
        val summary = vm.specialSummary
        if (summary != null && summary.uncachedPids.isNotEmpty()) {
            SpecialPullPromptDialog(summary = summary, vm = vm)
        }
    }

    vm.activeStickerPreview?.let { (payload, isMaster) ->
        ModesStickerPreviewDialog(
            payload = payload,
            isMasterSomua = isMaster,
            onDismiss = { vm.activeStickerPreview = null },
            onSavedToGallery = { msg -> vm.showSnack(msg) },
        )
    }

    vm.activeCompare?.let { cmp ->
        CompareSliderDialog(
            title = cmp.title,
            beforeBitmap = cmp.beforeBitmap,
            afterBitmap = cmp.afterBitmap,
            beforeLabel = cmp.beforeLabel,
            afterLabel = cmp.afterLabel,
            loading = cmp.loading,
            onDismiss = { vm.dismissCompare() },
        )
    }

    if (vm.showBatchImportDialog) {
        BatchImportDialog(
            engine = vm.batchImportEngine,
            initialCategory = vm.batchImportCategory,
            onDismiss = { vm.showBatchImportDialog = false },
            onApplied = { res ->
                vm.showBatchImportDialog = false
                vm.showSnack("批量导入完成：成功 ${res.appliedCount} 项，跳过 ${res.skippedCount} 项")
                vm.loadStyleStudio(force = true)
            },
        )
    }
}

@Composable
private fun ManageHubTab(vm: StudioViewModel) {
    val sub = vm.selectedManageSubTab
    val totalActive = remember(vm.activeSwaps, vm.activeModes) {
        vm.activeSwaps.map {
            AndroidSkinEngine.statusKey(it.targetPid, it.kind == "pet_video")
        }.distinct().size + vm.activeModes.size
    }
    Column(Modifier.fillMaxSize()) {
        val hasAppUpd = vm.updateInfo?.let { it.ok && it.hasUpdate } == true
        TabRow(selectedTabIndex = sub, containerColor = BgElev, contentColor = AccentBlue) {
            Tab(selected = sub == 0, onClick = { vm.selectedManageSubTab = 0 }, text = { Text("📦 已生效 ($totalActive)", fontSize = 12.5.sp) })
            Tab(
                selected = sub == 1,
                onClick = { vm.selectedManageSubTab = 1 },
                text = { Text(if (hasAppUpd) "🛡️ 权限设置 · 新版" else "🛡️ 权限设置", fontSize = 12.5.sp) },
            )
        }
        when (sub) {
            0 -> ActiveSwapsTab(vm)
            else -> SettingsAuthTab(vm)
        }
    }
}

@Composable
private fun SpecialPullPromptDialog(
    summary: AndroidSkinEngine.SpecialCacheSummary,
    vm: StudioViewModel,
) {
    var dontAskAgain by remember { mutableStateOf(false) }
    val sizeMb = summary.uncachedBytes / (1024.0 * 1024.0)
    val sizeText = if (sizeMb >= 1.0) "%.1f MB".format(sizeMb) else "${summary.uncachedBytes / 1024} KB"

    Dialog(onDismissRequest = { vm.dismissSpecialPullPrompt(dontAskAgain) }) {
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, AccentTeal),
            shape = RoundedCornerShape(18.dp),
        ) {
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    "🌟 一键拉取有演出的特殊模型？",
                    fontWeight = FontWeight.ExtraBold,
                    fontSize = 15.5.sp,
                    color = TextPrimary,
                )
                Text(
                    "检测到本地共有 ${summary.uncachedPids.size} 只包含完整演出的特殊/隐藏模型尚未缓存（约 $sizeText，已自动剔除无演出空壳）。\n拉取后即可在图鉴直接显示全部真身图并点开「🎬 演出」试看动作！",
                    fontSize = 12.5.sp,
                    color = TextSec,
                    lineHeight = 18.sp,
                )
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.clickable { dontAskAgain = !dontAskAgain },
                ) {
                    Checkbox(checked = dontAskAgain, onCheckedChange = { dontAskAgain = it })
                    Text("不再自动询问（可随时在「特殊/隐藏」页手动拉取）", fontSize = 11.5.sp, color = TextSec)
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(
                        onClick = { vm.dismissSpecialPullPrompt(dontAskAgain) },
                        modifier = Modifier.weight(1f),
                    ) { Text("暂不拉取", fontSize = 12.5.sp) }
                    Button(
                        onClick = { vm.pullAllUncachedSpecialModels() },
                        modifier = Modifier.weight(1f),
                    ) { Text("一键全部拉取", fontSize = 12.5.sp) }
                }
            }
        }
    }
}

@Composable
private fun NoticeModalDialog(vm: StudioViewModel) {
    val ctx = LocalContext.current
    val screenH = LocalConfiguration.current.screenHeightDp
    val maxDialogH = (screenH * 0.80f).coerceIn(360f, 640f).dp
    var dontShow by remember { mutableStateOf(vm.hideNoticeNextTime) }
    val bannerBmp = rememberAssetBitmap("notice_banner.jpg")

    fun copyQqGroup() {
        try {
            val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            cm?.setPrimaryClip(ClipData.newPlainText("SeerSkinQQGroup", "815984663"))
            vm.showSnack("已复制水友交流 QQ 群号：815984663")
        } catch (_: Throwable) {
            vm.showSnack("水友交流 QQ 群号：815984663")
        }
    }

    Dialog(
        onDismissRequest = { vm.dismissNotice(dontShow) },
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .widthIn(max = 520.dp)
                .fillMaxWidth(0.92f)
                .heightIn(max = maxDialogH),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
        ) {
            Column(Modifier.fillMaxWidth()) {
                // 1) Compact Header Banner + Always-visible top-right Close button
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(132.dp)
                        .clipToBounds(),
                ) {
                    if (bannerBmp != null) {
                        Image(
                            bitmap = bannerBmp.asImageBitmap(),
                            contentDescription = "哈基米欢迎配图",
                            contentScale = ContentScale.Crop,
                            modifier = Modifier.fillMaxSize(),
                        )
                    }
                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .background(
                                Brush.horizontalGradient(
                                    0.0f to Color(0xF00A0F1E),
                                    0.62f to Color(0xB40A0F1E),
                                    1.0f to Color(0x280A0F1E),
                                )
                            )
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        contentAlignment = Alignment.CenterStart,
                    ) {
                        Column(Modifier.fillMaxWidth(0.76f)) {
                            Surface(
                                color = Color(0x4414B8A6),
                                shape = RoundedCornerShape(6.dp),
                            ) {
                                Text(
                                    "SeerSkin Studio Android v${BuildConfig.VERSION_NAME}",
                                    color = Color(0xFF5EEAD4),
                                    fontSize = 10.5.sp,
                                    fontWeight = FontWeight.Bold,
                                    modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp),
                                )
                            }
                            Spacer(Modifier.height(5.dp))
                            Text(
                                "欢迎使用赛尔号安卓换肤工作台 ✨",
                                color = Color.White,
                                fontWeight = FontWeight.ExtraBold,
                                fontSize = 15.5.sp,
                                lineHeight = 20.sp,
                            )
                            Spacer(Modifier.height(3.dp))
                            Text(
                                "Minakami佑栖 & 哈基米 (Gemini)",
                                color = Color(0xFFFDE68A),
                                fontSize = 11.5.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                    IconButton(
                        onClick = { vm.dismissNotice(dontShow) },
                        modifier = Modifier
                            .align(Alignment.TopEnd)
                            .padding(6.dp)
                            .size(32.dp)
                            .clip(CircleShape)
                            .background(Color(0x990A0F1E)),
                    ) {
                        Icon(
                            Icons.Default.Close,
                            contentDescription = "关闭公告",
                            tint = Color.White,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }

                // 2) Independently scrollable middle body (never pushes footer off-screen!)
                Column(
                    modifier = Modifier
                        .weight(1f, fill = false)
                        .verticalScroll(rememberScrollState())
                        .padding(horizontal = 15.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    val upd = vm.updateInfo
                    if (upd != null && upd.ok && upd.hasUpdate) {
                        Surface(
                            color = Color(0x2210B981),
                            shape = RoundedCornerShape(12.dp),
                            border = BorderStroke(1.dp, Color(0x6610B981)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(
                                        "✨ 发现新版本 v${upd.latestVersion}",
                                        fontWeight = FontWeight.ExtraBold,
                                        fontSize = 13.sp,
                                        color = AccentEmerald,
                                    )
                                    SmallBadge("v${upd.currentVersion} → v${upd.latestVersion}", AccentEmerald, Color(0x2410B981))
                                }
                                if (upd.highlights.isNotEmpty()) {
                                    upd.highlights.take(2).forEach { hl ->
                                        Text("• $hl", fontSize = 11.5.sp, color = TextPrimary, lineHeight = 16.sp)
                                    }
                                }
                                Button(
                                    onClick = {
                                        vm.dismissNotice(dontShow)
                                        vm.selectedManageSubTab = 1
                                        vm.selectedMainTab = 4
                                    },
                                    modifier = Modifier.fillMaxWidth(),
                                    contentPadding = PaddingValues(vertical = 6.dp),
                                ) {
                                    Text("⬇️ 前往设置页下载新版", fontSize = 12.sp)
                                }
                            }
                        }
                    }

                    // Click-to-copy QQ group & SWF contribution info bar
                    Surface(
                        color = BgElev,
                        shape = RoundedCornerShape(10.dp),
                        border = BorderStroke(1.dp, BorderBlue),
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { copyQqGroup() },
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 11.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Column(Modifier.weight(1f)) {
                                Text(
                                    "💬 水友交流 & 自制 SWF 投稿群：815984663",
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = AccentBlue,
                                )
                                Text(
                                    "点此一键复制群号 · 欢迎反馈建议或投稿自制动画上架展厅",
                                    fontSize = 10.5.sp,
                                    color = TextSec,
                                )
                            }
                            Text("复制", fontSize = 11.5.sp, fontWeight = FontWeight.Bold, color = AccentTeal)
                        }
                    }

                    Text(
                        "• v1.8.1 体验焕新：顶栏与「管理 → 权限设置」新增「☀️ 浅色 / 🌙 深色 / 跟随系统」主题切换；同步支持 142 款精灵与技能属性图标自定义、次世代 Spine 双形态（如 1400871 / 2900871）无缝联动换肤，并优化公告弹窗固定底栏。",
                        fontSize = 12.sp,
                        color = TextSkyHighlight,
                        lineHeight = 17.sp,
                    )
                    Text(
                        "• 核心玩法全覆盖：自由换肤 & 40 款 SWF 展厅、99 支赛计大招影院、P5R 战斗结算排版、5,872 只精灵立绘/214 专属战斗框/346 专属印记、名片/头像/81 表情一键升动态、3,848 枚刻印贴图与品质、5 槽配音与看板语音、苏摩混血捏团子与群星牌顶配 DIY。",
                        fontSize = 12.sp,
                        color = AccentTeal,
                        lineHeight = 17.sp,
                    )
                    Text(
                        "• 免费开源 · 纯本地改贴图：首次修改自动备份官方原包，周更打开自动重载，随时可单只或一键 100% 还原官方。",
                        fontSize = 12.sp,
                        color = TextSec,
                        lineHeight = 17.sp,
                    )
                }

                // 3) Pinned footer bar (ALWAYS visible and clickable on every phone screen!)
                HorizontalDivider(color = BorderBlue)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(BgElev)
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.clickable { dontShow = !dontShow },
                    ) {
                        Checkbox(checked = dontShow, onCheckedChange = { dontShow = it })
                        Text("不再自动弹出", fontSize = 12.sp, color = TextSec)
                    }
                    Button(
                        onClick = { vm.dismissNotice(dontShow) },
                        contentPadding = PaddingValues(horizontal = 18.dp, vertical = 8.dp),
                    ) {
                        Text("✅ 开始使用", fontWeight = FontWeight.Bold, fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SwapCatalogTab(vm: StudioViewModel) {
    var targetPid by remember { mutableStateOf("") }
    var skinPid by remember { mutableStateOf("") }
    var cachePidsInput by remember { mutableStateOf("") }
    var cacheIncludeHead by remember { mutableStateOf(true) }
    var showCachePanel by remember { mutableStateOf(false) }
    var showMoreFilters by remember { mutableStateOf(false) }
    var syncHead by remember { mutableStateOf(true) }
    var pairTransform by remember { mutableStateOf(true) }
    var searchQuery by remember { mutableStateOf("") }
    var filterMode by remember { mutableStateOf("cached") } // cached | special | spine | skin | transform | all
    var specialSubFilter by remember { mutableStateOf("all") } // all | 5000 | 10000 | duel | shadow | noanim
    var displayLimit by remember { mutableIntStateOf(120) }
    var previewDialogPet by remember { mutableStateOf<Pair<String, AndroidSkinEngine.PetCatalogItem?>?>(null) }
    var animPreviewPid by remember { mutableStateOf<String?>(null) }
    var showSwapAvatarCrop by remember { mutableStateOf(false) }
    var customSwapHeadBmp by remember { mutableStateOf<Bitmap?>(null) }

    // Clear custom cropped swap head whenever user switches to a different skin
    LaunchedEffect(skinPid) {
        customSwapHeadBmp?.let { if (!it.isRecycled) it.recycle() }
        customSwapHeadBmp = null
    }
    DisposableEffect(Unit) {
        onDispose {
            customSwapHeadBmp?.let { if (!it.isRecycled) it.recycle() }
        }
    }

    LaunchedEffect(vm.pendingCatalogSearch) {
        val q = vm.pendingCatalogSearch
        if (!q.isNullOrEmpty()) {
            filterMode = "all"
            searchQuery = q
            displayLimit = 120
            vm.pendingCatalogSearch = null
        }
    }

    val targetIds = remember(targetPid) {
        targetPid.trim()
            .split(Regex("[\\s,，;；/]+"))
            .map { it.removePrefix("#").trim() }
            .filter { it.isNotEmpty() && it.all(Char::isDigit) }
            .distinct()
    }
    val primaryTargetPid = targetIds.firstOrNull().orEmpty()
    val targetItem = remember(primaryTargetPid, vm.catalog) { vm.catalog.firstOrNull { it.id == primaryTargetPid } }
    val hasAnyTransformTarget = remember(targetIds, vm.catalog) {
        val byId = vm.catalog.associateBy { it.id }
        targetIds.any { (byId[it]?.transform ?: 0) > 0 }
    }
    val skinItem = remember(skinPid, vm.catalog) { vm.catalog.firstOrNull { it.id == skinPid.trim().removePrefix("#") } }

    val (filteredAll, specialCounts) = remember(vm.catalog, searchQuery, filterMode, specialSubFilter, vm.catalogOrderDesc) {
        AndroidSkinEngine.filterAndSortCatalog(
            items = vm.catalog,
            query = searchQuery,
            filterMode = filterMode,
            specialSubFilter = specialSubFilter,
            descOrder = vm.catalogOrderDesc,
        )
    }
    val filtered = remember(filteredAll, displayLimit) { filteredAll.take(displayLimit) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // v2.0.0 Quick shortcuts bar: Skill Videos & Speed / Avatar Dressup / Batch Import
        item {
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                item {
                    AssistChip(
                        onClick = {
                            vm.selectedWorkshopSubTab = 4
                            vm.selectedMainTab = 3
                        },
                        label = { Text("🎞️ 技能视频 & 倍速", fontSize = 12.sp, fontWeight = FontWeight.SemiBold) },
                    )
                }
                item {
                    AssistChip(
                        onClick = { vm.jumpToAvatarDressup(0) },
                        label = { Text("👔 赛尔套装 & 坐骑", fontSize = 12.sp, fontWeight = FontWeight.SemiBold) },
                    )
                }
                item {
                    AssistChip(
                        onClick = { vm.openBatchImport(com.minakami.seerskin.core.BatchImportEngine.CAT_PET_TYPE) },
                        label = { Text("📂 批量换散装图包", fontSize = 12.sp, fontWeight = FontWeight.SemiBold) },
                    )
                }
            }
        }

        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text("⚡ 自由换肤", fontWeight = FontWeight.ExtraBold, fontSize = 16.sp, color = TextPrimary)
                            Text(
                                "第 1 步选要改的精灵（可多选），第 2 步选想要的皮肤外观",
                                fontSize = 11.5.sp,
                                color = TextSec,
                            )
                        }
                        if (targetPid.isNotBlank() || skinPid.isNotBlank()) {
                            TextButton(
                                onClick = { targetPid = ""; skinPid = "" },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                            ) { Text("清空", fontSize = 11.5.sp, color = TextSec) }
                        }
                    }

                    // Step 1: Target pet(s) with avatar preview + searchable multi-select
                    Row(
                        verticalAlignment = Alignment.Top,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        PetAvatarBox(
                            pid = primaryTargetPid,
                            item = targetItem,
                            vm = vm,
                            boxSize = 48.dp,
                            onClick = if (primaryTargetPid.isNotEmpty()) {
                                { previewDialogPet = primaryTargetPid to targetItem }
                            } else null,
                        )
                        PetPickerField(
                            value = targetPid,
                            onValueChange = { targetPid = it },
                            label = "① 要被替换的精灵（支持多选批量）",
                            placeholder = "点右侧「选多只」搜中文名，或输序号",
                            vm = vm,
                            multiSelect = true,
                            pickerTitle = "选择要被替换的目标精灵（可多选）",
                            defaultFilter = "cached",
                            supportingHint = "如把你仓库里的精灵换成别的外观，可一次多选几只",
                            modifier = Modifier.weight(1f),
                        )
                    }

                    // Step 2: Skin appearance with avatar preview + searchable single-select
                    Row(
                        verticalAlignment = Alignment.Top,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        PetAvatarBox(
                            pid = skinPid.trim().removePrefix("#"),
                            item = skinItem,
                            vm = vm,
                            boxSize = 48.dp,
                            onClick = if (skinPid.trim().isNotEmpty()) {
                                { previewDialogPet = skinPid.trim().removePrefix("#") to skinItem }
                            } else null,
                        )
                        PetPickerField(
                            value = skinPid,
                            onValueChange = { skinPid = it },
                            label = "② 替换成的皮肤外观",
                            placeholder = "点右侧「选精灵」搜名称，未缓存也会自动拉取",
                            vm = vm,
                            multiSelect = false,
                            pickerTitle = "选择想要替换成的皮肤外观",
                            defaultFilter = "all",
                            supportingHint = skinItem?.let { describeItemShort(it, forSkin = true) }
                                ?: "支持原皮、付费皮肤、特殊建模（无官方头像会自动用实机模型生成）",
                            modifier = Modifier.weight(1f),
                        )
                    }

                    // Active warning banner for the 122 verified legacy low-res vector special models
                    if (skinItem != null && skinItem.remasterRecommended) {
                        Surface(
                            color = BgWarnBanner,
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, AccentAmber.copy(alpha = 0.75f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 9.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Text(
                                    "⚠️ 「${skinItem.name} #${skinItem.id}」属于早期低清矢量建模，直接替换可能出现模糊或黑脸！",
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = Color(0xFFFDE68A),
                                    lineHeight = 17.sp,
                                )
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(
                                        "推荐先用官服 F 端矢量高清重制，画质立刻变清晰",
                                        fontSize = 11.sp,
                                        color = Color(0xFFE5E7EB),
                                        modifier = Modifier.weight(1f),
                                    )
                                    Spacer(Modifier.width(8.dp))
                                    FilledTonalButton(
                                        onClick = { vm.fetchOfficialSwfAndLoad(skinItem.id, isSkin = false, preset8k = true) },
                                        enabled = !vm.isBusy,
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                    ) { Text("💎 一键高清重制", fontSize = 11.5.sp) }
                                }
                            }
                        }
                    }

                    if (hasAnyTransformTarget) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(8.dp))
                                .background(Color(0x2214B8A6))
                                .clickable { pairTransform = !pairTransform }
                                .padding(horizontal = 10.dp, vertical = 6.dp),
                        ) {
                            Checkbox(checked = pairTransform, onCheckedChange = { pairTransform = it })
                            Text(
                                "检测到所选目标含变形双形态，同时联动替换变形后外观",
                                fontSize = 12.sp,
                                color = AccentTeal,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.clickable { syncHead = !syncHead },
                        ) {
                            Checkbox(checked = syncHead, onCheckedChange = { syncHead = it })
                            Text("同步替换头像", fontSize = 13.sp, color = TextPrimary)
                        }
                        if (syncHead && skinPid.isNotBlank()) {
                            OutlinedButton(
                                onClick = { showSwapAvatarCrop = true },
                                enabled = vm.gameValid && !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) {
                                Text(
                                    if (customSwapHeadBmp != null) "✂️ 重调头像" else "✂️ 选头像 / 微调",
                                    fontSize = 11.5.sp,
                                    color = AccentTeal,
                                )
                            }
                        }
                    }

                    if (syncHead && customSwapHeadBmp != null && !customSwapHeadBmp!!.isRecycled) {
                        Surface(
                            color = Color(0x1F14B8A6),
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.6f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Image(
                                    bitmap = customSwapHeadBmp!!.asImageBitmap(),
                                    contentDescription = "已自选头像",
                                    contentScale = ContentScale.Crop,
                                    modifier = Modifier
                                        .size(34.dp)
                                        .clip(RoundedCornerShape(6.dp))
                                        .border(1.dp, AccentTeal, RoundedCornerShape(6.dp)),
                                )
                                Text(
                                    "已自选 200×200 微调头像（本次换肤将直接使用此图）",
                                    fontSize = 11.5.sp,
                                    color = Color(0xFFCCFBF1),
                                    modifier = Modifier.weight(1f),
                                )
                                TextButton(
                                    onClick = {
                                        customSwapHeadBmp?.let { if (!it.isRecycled) it.recycle() }
                                        customSwapHeadBmp = null
                                    },
                                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                                ) { Text("恢复自动", fontSize = 11.sp, color = TextSec) }
                            }
                        }
                    }

                    Button(
                        onClick = {
                            vm.performSwap(
                                targetPidsRaw = targetPid,
                                skinPid = skinPid,
                                syncHead = syncHead,
                                pairTransform = pairTransform,
                                customHeadBitmap = if (syncHead) customSwapHeadBmp else null,
                            )
                        },
                        enabled = vm.gameValid && targetIds.isNotEmpty() && skinPid.isNotBlank() && !vm.isBusy,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Icon(Icons.Default.Bolt, null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text(if (targetIds.size > 1) "批量换肤 (${targetIds.size} 只)" else "立即执行换肤")
                    }
                }
            }
        }

        // Beginner-friendly 1-tap shortcut for single-pet avatar replacement (no model swap needed!)
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.55f)),
                shape = RoundedCornerShape(12.dp),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable {
                            vm.selectedMainTab = 3
                            vm.selectedWorkshopSubTab = 6
                        }
                        .padding(horizontal = 14.dp, vertical = 11.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            "🖼️ 只想单换精灵头像 / 导图集？",
                            fontWeight = FontWeight.Bold,
                            fontSize = 13.sp,
                            color = TextPrimary,
                        )
                        Text(
                            "不换模型，直接从相册手势裁切替换任意精灵的战斗与背包头像",
                            fontSize = 11.5.sp,
                            color = TextSec,
                        )
                    }
                    Text(
                        "点此直达 →",
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 12.sp,
                        color = AccentTeal,
                    )
                }
            }
        }

        // Collapsible advanced CDN pull card (saves precious mobile viewport space for beginners!)
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue.copy(alpha = 0.7f)),
                shape = RoundedCornerShape(12.dp),
            ) {
                Column(Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { showCachePanel = !showCachePanel },
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            "📥 高级工具：手动从官服拉取指定序号缓存",
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 13.sp,
                            color = AccentTeal,
                        )
                        Icon(
                            if (showCachePanel) Icons.Default.ExpandLess else Icons.Default.ExpandMore,
                            contentDescription = null,
                            tint = TextSec,
                        )
                    }
                    if (showCachePanel) {
                        Spacer(Modifier.height(10.dp))
                        PetPickerField(
                            value = cachePidsInput,
                            onValueChange = { cachePidsInput = it },
                            label = "选择或输入要拉取的精灵序号（可多选）",
                            placeholder = "如 15003, 5357, 15823",
                            vm = vm,
                            multiSelect = true,
                            pickerTitle = "搜索并多选要拉取缓存的精灵",
                            defaultFilter = "uncached",
                            supportingHint = "换肤时软件会自动拉取，这里用于提前下载隐藏/测试序号缓存",
                        )
                        Spacer(Modifier.height(8.dp))
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier.clickable { cacheIncludeHead = !cacheIncludeHead },
                            ) {
                                Checkbox(checked = cacheIncludeHead, onCheckedChange = { cacheIncludeHead = it })
                                Text("同步拉取头像", fontSize = 12.5.sp, color = TextPrimary)
                            }
                            FilledTonalButton(
                                onClick = { vm.cachePetsFromCdn(cachePidsInput, cacheIncludeHead) },
                                enabled = vm.gameValid && cachePidsInput.isNotBlank() && !vm.isBusy,
                            ) {
                                Text("从官服拉取缓存", fontSize = 12.5.sp)
                            }
                        }
                    }
                }
            }
        }

        item {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = searchQuery,
                    onValueChange = {
                        searchQuery = it
                        displayLimit = 120
                    },
                    placeholder = { Text("搜索本地图鉴（中文名/序号/备注，如 雷伊 / 废案 / 英卡洛斯）") },
                    leadingIcon = { Icon(Icons.Default.Search, null) },
                    trailingIcon = if (searchQuery.isNotEmpty()) {
                        {
                            IconButton(onClick = { searchQuery = ""; displayLimit = 120 }) {
                                Icon(Icons.Default.Close, contentDescription = "清除搜索", modifier = Modifier.size(18.dp))
                            }
                        }
                    } else null,
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                // Primary beginner-friendly filter row (5 core categories + sort + expandable advanced categories)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    LazyRow(
                        modifier = Modifier.weight(1f),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        val primaryTabs = listOf(
                            "cached" to "已缓存",
                            "special" to "🌟 特殊建模",
                            "skin" to "精灵皮肤",
                            "transform" to "含变形",
                            "all" to "全部",
                        )
                        items(primaryTabs, key = { it.first }) { (key, lbl) ->
                            FilterChip(
                                selected = filterMode == key,
                                onClick = {
                                    filterMode = key
                                    displayLimit = 120
                                },
                                label = { Text(lbl, fontSize = 11.5.sp, maxLines = 1) },
                            )
                        }
                        item(key = "more_btn") {
                            val isAdvancedSelected = filterMode !in setOf("cached", "special", "skin", "transform", "all")
                            FilterChip(
                                selected = showMoreFilters || isAdvancedSelected,
                                onClick = { showMoreFilters = !showMoreFilters },
                                label = {
                                    Text(
                                        if (showMoreFilters) "更多分类 ▴" else "更多分类 ▾",
                                        fontSize = 11.5.sp,
                                        maxLines = 1,
                                    )
                                },
                            )
                        }
                    }
                    FilterChip(
                        selected = false,
                        onClick = {
                            vm.toggleCatalogOrder()
                            displayLimit = 120
                        },
                        label = {
                            Text(
                                if (vm.catalogOrderDesc) "⬇ 倒序" else "⬆ 正序",
                                fontSize = 11.5.sp,
                                maxLines = 1,
                            )
                        },
                    )
                }

                if (showMoreFilters || filterMode !in setOf("cached", "special", "skin", "transform", "all")) {
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val advTabs = listOf(
                            "uncached" to "未缓存",
                            "spine" to "✨ Spine演出",
                            "boss" to "活动/BOSS",
                            "real_id" to "复用原模型",
                            "ui_flypet" to "UI飞宠",
                            "config_only" to "仅配置",
                            "noanim" to "无演出空壳",
                        )
                        items(advTabs, key = { it.first }) { (key, lbl) ->
                            FilterChip(
                                selected = filterMode == key,
                                onClick = {
                                    filterMode = key
                                    displayLimit = 120
                                },
                                label = { Text(lbl, fontSize = 11.sp, maxLines = 1) },
                            )
                        }
                    }
                }

                if (filterMode == "special") {
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val subTabs = listOf(
                            "all" to "全部有演出 (${specialCounts.all})",
                            "5000" to "5001~6000 绝版隐藏 (${specialCounts.range5000})",
                            "10000" to "10000+ 特殊BOSS·联动 (${specialCounts.range10000})",
                            "duel" to "绝版对决·神裁 (${specialCounts.duel})",
                            "shadow" to "分身·幻影 (${specialCounts.shadow})",
                            "noanim" to "🚫 无演出空壳 (${specialCounts.noanim})",
                        )
                        items(subTabs, key = { it.first }) { (key, lbl) ->
                            FilterChip(
                                selected = specialSubFilter == key,
                                onClick = {
                                    specialSubFilter = key
                                    displayLimit = 120
                                },
                                label = { Text(lbl, fontSize = 11.sp, maxLines = 1) },
                            )
                        }
                    }

                    val spSummary = vm.specialSummary
                    if (spSummary != null && spSummary.uncachedPids.isNotEmpty() && vm.gameValid) {
                        val mb = spSummary.uncachedBytes / (1024.0 * 1024.0)
                        val szStr = if (mb >= 1.0) "%.1f MB".format(mb) else "${spSummary.uncachedBytes / 1024} KB"
                        Surface(
                            color = Color(0xFF132238),
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.6f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    text = "有 ${spSummary.uncachedPids.size} 只特殊模型未缓存（约 $szStr），拉取后可预览全部真身图与演出",
                                    fontSize = 11.5.sp,
                                    color = Color(0xFFCCFBF1),
                                    modifier = Modifier.weight(1f),
                                )
                                Spacer(Modifier.width(8.dp))
                                FilledTonalButton(
                                    onClick = { vm.pullAllUncachedSpecialModels() },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                ) { Text("📥 一键全部拉取", fontSize = 11.5.sp, maxLines = 1) }
                            }
                        }
                    }
                }

                Text(
                    "共匹配 ${filteredAll.size} 只（当前显示 ${filtered.size}）",
                    fontSize = 11.5.sp,
                    color = TextSec,
                )
            }
        }

        if (filtered.isEmpty()) {
            item {
                Text(
                    if (!vm.gameValid) "请先在右下角「权限设置」完成授权以读取本地图鉴。"
                    else "没有匹配的精灵（可切换到「全部」或输入序号手动拉取缓存）。",
                    color = TextSec,
                    fontSize = 13.sp,
                    modifier = Modifier.padding(16.dp),
                )
            }
        } else {
            items(filtered, key = { it.id }) { pet ->
                PetCatalogCard(
                    pet = pet,
                    vm = vm,
                    onPickTarget = { targetPid = pet.id },
                    onPickSkin = { skinPid = pet.id },
                    onPullCache = { vm.cachePetsFromCdn(pet.id, true) },
                    onPreviewAvatar = { previewDialogPet = pet.id to pet },
                    onPreviewAnim = { animPreviewPid = pet.id },
                    onJumpMigrated = { mp ->
                        filterMode = "all"
                        searchQuery = mp
                        displayLimit = 120
                    },
                    onFlashRevive = { pid -> vm.fetchOfficialSwfAndLoad(pid, isSkin = false, preset8k = false) },
                    onFlashRemaster = { pid -> vm.fetchOfficialSwfAndLoad(pid, isSkin = false, preset8k = true) },
                )
            }
            if (filtered.size < filteredAll.size) {
                item {
                    OutlinedButton(
                        onClick = { displayLimit += 120 },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("加载更多（还有 ${filteredAll.size - filtered.size} 只）", fontSize = 12.5.sp)
                    }
                }
            }
        }
    }

    val activePreview = previewDialogPet
    if (activePreview != null) {
        val (pPid, pItem) = activePreview
        Dialog(onDismissRequest = { previewDialogPet = null }) {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(16.dp),
            ) {
                Column(
                    modifier = Modifier.padding(18.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    PetAvatarBox(pid = pPid, item = pItem, vm = vm, boxSize = 240.dp)
                    Text(
                        text = "${pItem?.name ?: "精灵 #$pPid"}  #$pPid",
                        fontWeight = FontWeight.Bold,
                        fontSize = 15.sp,
                        color = TextPrimary,
                    )
                    pItem?.let {
                        Text(
                            text = describeItemShort(it),
                            fontSize = 12.sp,
                            color = TextSec,
                        )
                        if (it.specialNote.isNotEmpty()) {
                            Text(
                                text = "💡 ${it.specialNote}",
                                fontSize = 12.sp,
                                color = AccentTeal,
                                lineHeight = 17.sp,
                            )
                        }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        OutlinedButton(
                            onClick = {
                                targetPid = pPid
                                previewDialogPet = null
                            },
                            modifier = Modifier.weight(1f),
                        ) { Text("设为目标", fontSize = 12.5.sp) }
                        FilledTonalButton(
                            onClick = {
                                skinPid = pPid
                                previewDialogPet = null
                            },
                            modifier = Modifier.weight(1f),
                        ) { Text("设为皮肤", fontSize = 12.5.sp) }
                    }
                    if (pItem == null || (!pItem.isEmptyShell && !pItem.isConfigOnly && !pItem.isUiFlypet)) {
                        OutlinedButton(
                            onClick = {
                                previewDialogPet = null
                                animPreviewPid = pPid
                            },
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text("🎬 观看全部演出动画", fontSize = 12.5.sp) }
                    }
                }
            }
        }
    }

    val activeAnimPid = animPreviewPid
    if (activeAnimPid != null) {
        PetAnimationPreviewDialog(
            initialPid = activeAnimPid,
            vm = vm,
            onPickTarget = { targetPid = it },
            onPickSkin = { skinPid = it },
            onDismiss = { animPreviewPid = null },
        )
    }

    if (showSwapAvatarCrop && skinPid.isNotBlank()) {
        val cleanSkin = skinPid.trim().removePrefix("#").trim()
        AvatarCropDialog(
            title = "✂️ 选头像 / 微调（皮肤 #$cleanSkin）",
            targetPid = primaryTargetPid.ifEmpty { cleanSkin },
            skinPidHint = cleanSkin,
            vm = vm,
            confirmLabel = "✅ 用于本次换肤",
            onConfirm = { cropped ->
                customSwapHeadBmp?.let { if (!it.isRecycled) it.recycle() }
                customSwapHeadBmp = cropped
                showSwapAvatarCrop = false
            },
            onDismiss = { showSwapAvatarCrop = false },
        )
    }
}

private fun describeItemShort(it: AndroidSkinEngine.PetCatalogItem, forSkin: Boolean = false): String = when {
    it.isEmptyShell -> "${it.name} · 无演出空壳"
    it.isUiFlypet -> "${it.name} · 仅UI飞宠(无战斗模型)"
    it.isConfigOnly -> "${it.name} · 仅配置(无资源)"
    it.hasRealIdConflict -> "${it.name} · 独立包/实调 #${it.realId}"
    it.modelKind == "real_id" -> if (forSkin) "${it.name} · 复用 #${it.realId}(自动解析)" else "${it.name} · 复用 #${it.realId}"
    it.cached -> "${it.name} · 已缓存"
    else -> "${it.name} · 未缓存(换肤自动拉取)"
}

@Composable
private fun PetAvatarBox(
    pid: String,
    item: AndroidSkinEngine.PetCatalogItem?,
    vm: StudioViewModel,
    boxSize: androidx.compose.ui.unit.Dp = 48.dp,
    onClick: (() -> Unit)? = null,
) {
    val bmp by produceState<Bitmap?>(
        initialValue = null,
        key1 = pid,
        key2 = item?.avatarKind,
        key3 = item?.avatarPid,
    ) {
        value = when {
            pid.isEmpty() || !pid.all { it.isDigit() } -> null
            item != null -> vm.loadAvatarBitmap(item)
            else -> vm.loadAvatarBitmapByPid(pid)
        }
    }

    val shape = RoundedCornerShape(10.dp)
    val isThumb = item?.avatarKind == "model_thumb"
    Box(
        modifier = Modifier
            .size(boxSize)
            .clip(shape)
            .background(if (isThumb) Color(0xFF151E32) else Color(0xFF111827))
            .border(1.dp, BorderBlue, shape)
            .let { mod -> if (onClick != null) mod.clickable(onClick = onClick) else mod },
        contentAlignment = Alignment.Center,
    ) {
        when {
            item?.avatarKind == "no_anim" -> Text(
                "无演出",
                fontSize = 10.sp,
                color = TextSec,
                maxLines = 1,
            )
            bmp != null -> Image(
                bitmap = bmp!!.asImageBitmap(),
                contentDescription = item?.name ?: pid,
                contentScale = if (isThumb) ContentScale.Fit else ContentScale.Crop,
                modifier = if (isThumb) Modifier.fillMaxSize().padding(2.dp) else Modifier.fillMaxSize(),
            )
            else -> Text(
                if (pid.isNotEmpty()) "#$pid" else "—",
                fontSize = 10.sp,
                color = TextSec,
                maxLines = 1,
                overflow = TextOverflow.Clip,
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun PetCatalogCard(
    pet: AndroidSkinEngine.PetCatalogItem,
    vm: StudioViewModel,
    onPickTarget: () -> Unit,
    onPickSkin: () -> Unit,
    onPullCache: () -> Unit,
    onPreviewAvatar: () -> Unit,
    onPreviewAnim: () -> Unit,
    onJumpMigrated: (String) -> Unit,
    onFlashRevive: (String) -> Unit,
    onFlashRemaster: (String) -> Unit,
) {
    Card(
        colors = CardDefaults.cardColors(containerColor = BgCard),
        border = BorderStroke(1.dp, BorderBlue),
        shape = RoundedCornerShape(12.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                PetAvatarBox(pid = pet.id, item = pet, vm = vm, boxSize = 48.dp, onClick = onPreviewAvatar)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            pet.name,
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp,
                            color = TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            "#${pet.id}",
                            fontSize = 11.5.sp,
                            color = TextSec,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(5.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        when {
                            pet.isEmptyShell -> {
                                SmallBadge("无演出", AccentDanger, Color(0x22EF4444))
                                if (pet.migratedTo.isNotEmpty()) {
                                    SmallBadge("已迁 #${pet.migratedTo}", AccentTeal, Color(0x2214B8A6))
                                }
                                if (pet.hasRealIdConflict) {
                                    SmallBadge("实调 #${pet.realId}", AccentAmber, Color(0x22F59E0B))
                                }
                            }
                            pet.remasterRecommended -> {
                                SmallBadge("已缓存·待重制", Color(0xFF4ADE80), Color(0x224ADE80))
                            }
                            pet.hasRealIdConflict -> {
                                SmallBadge("独立包", Color(0xFF4ADE80), Color(0x224ADE80))
                                SmallBadge("实调 #${pet.realId}", AccentAmber, Color(0x22F59E0B))
                            }
                            pet.isUiFlypet -> SmallBadge("仅UI飞宠", Color(0xFF60A5FA), Color(0x2260A5FA))
                            pet.isConfigOnly -> SmallBadge(
                                if (pet.hasHead) "仅配置·含头像" else "仅配置",
                                Color(0xFF94A3B8),
                                Color(0x2294A3B8),
                            )
                            pet.modelKind == "skilltimeline" -> SmallBadge("Spine已缓存", Color(0xFF38BDF8), Color(0x2238BDF8))
                            pet.modelKind == "ppets" -> SmallBadge("已缓存", Color(0xFF4ADE80), Color(0x224ADE80))
                            pet.modelKind == "real_id" -> SmallBadge("复用 #${pet.realId}", AccentTeal, Color(0x2214B8A6))
                            else -> SmallBadge("未缓存", TextSec, Color(0x1A94A3B8))
                        }
                        when (pet.kindTag) {
                            "skin" -> SmallBadge("皮肤", AccentAmber, Color(0x22F59E0B))
                            "special" -> SmallBadge("特殊模型", Color(0xFFA78BFA), Color(0x268B5CF6))
                            "boss" -> SmallBadge("活动/BOSS", Color(0xFF94A3B8), Color(0x2464748B))
                            "transform" -> SmallBadge("变形形态", AccentTeal, Color(0x2214B8A6))
                        }
                        if (pet.transform > 0) {
                            SmallBadge("变形 #${pet.transform}", AccentTeal, Color(0x2214B8A6))
                        }
                    }
                    if (pet.specialNote.isNotEmpty()) {
                        Text(
                            text = "💡 ${pet.specialNote}",
                            fontSize = 11.sp,
                            color = AccentTeal,
                            lineHeight = 15.sp,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }

            FlowRow(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                OutlinedButton(
                    onClick = onPickTarget,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                ) { Text("设为目标", fontSize = 12.sp) }
                FilledTonalButton(
                    onClick = onPickSkin,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                ) { Text("设为皮肤", fontSize = 12.sp) }
                if (!pet.isEmptyShell && !pet.isConfigOnly && !pet.isUiFlypet) {
                    OutlinedButton(
                        onClick = onPreviewAnim,
                        enabled = vm.gameValid,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("🎬 预览", fontSize = 12.sp) }
                }
                if (!pet.cached && pet.modelKind != "real_id" && !pet.isEmptyShell && !pet.isConfigOnly && !pet.isUiFlypet) {
                    OutlinedButton(
                        onClick = onPullCache,
                        enabled = vm.gameValid && !vm.isBusy,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("📥 缓存", fontSize = 12.sp) }
                }
                if (pet.migratedTo.isNotEmpty()) {
                    OutlinedButton(
                        onClick = { onJumpMigrated(pet.migratedTo) },
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("↪ 查看 #${pet.migratedTo}", fontSize = 11.5.sp, color = AccentTeal) }
                }
                if (pet.canFlashRevive) {
                    OutlinedButton(
                        onClick = { onFlashRevive(pet.id) },
                        enabled = !vm.isBusy,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("✨ F端复活", fontSize = 11.5.sp, color = AccentAmber) }
                }
                if (pet.canFlashRemaster) {
                    OutlinedButton(
                        onClick = { onFlashRemaster(pet.id) },
                        enabled = !vm.isBusy,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) {
                        Text(
                            "💎 高清重制(防糊)",
                            fontSize = 11.5.sp,
                            color = Color(0xFF38BDF8),
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun WorkshopTab(vm: StudioViewModel) {
    // Beginner-friendly order: Community SWF gallery -> SWF Converter -> SeerPlan Theater (99) -> Video Speed/Bind
    val subTab = vm.selectedWorkshopSubTab
    val commCnt = vm.communitySnapshot?.items?.size ?: 40
    val spCnt = vm.seerPlanItems.size.let { if (it > 0) it else 99 }
    val tabs = listOf(
        "🎨 界面·装扮",
        "🎭 玩家自制 ($commCnt)",
        "⚡ SWF 转换",
        "🎬 赛计大招 ($spCnt)",
        "⏩ 演出倍速",
        "🧬 多形态改调用",
        "🖼️ 精灵头像/图集",
        "✨ 作者自制",
    )

    Column(Modifier.fillMaxSize()) {
        ScrollableTabRow(
            selectedTabIndex = subTab.coerceIn(0, tabs.lastIndex),
            containerColor = BgElev,
            edgePadding = 12.dp,
        ) {
            tabs.forEachIndexed { idx, title ->
                Tab(
                    selected = subTab == idx,
                    onClick = { vm.selectedWorkshopSubTab = idx },
                    text = { Text(title, fontSize = 13.sp, maxLines = 1) },
                )
            }
        }
        when (subTab) {
            0 -> StyleStudioSubTab(vm)
            1 -> CommunitySwfSubTab(vm)
            2 -> SwfWorkshopSubTab(vm)
            3 -> SeerPlanTheaterSubTab(vm)
            4 -> PetVideosSpeedSubTab(vm)
            5 -> SpecialCallSubTab(vm)
            6 -> CustomImportSubTab(vm)
            else -> BuiltinAuthorSkinsSubTab(vm)
        }
    }
}

@Composable
private fun SeerPlanTheaterSubTab(vm: StudioViewModel) {
    var query by remember { mutableStateOf("") }
    var filterMode by remember { mutableStateOf("all") } // all | audio | downloaded
    var activeBindItem by remember { mutableStateOf<SeerPlanRepository.SeerPlanItem?>(null) }

    val allItems = vm.seerPlanItems
    val dlCount = remember(allItems) { allItems.count { it.downloaded } }
    val audCount = remember(allItems) { allItems.count { it.hasAudio } }
    val filtered = remember(allItems, query, filterMode) {
        val q = query.trim().lowercase()
        allItems.filter { it ->
            val passFilter = when (filterMode) {
                "audio" -> it.hasAudio
                "downloaded" -> it.downloaded
                else -> true
            }
            if (!passFilter) return@filter false
            if (q.isEmpty()) return@filter true
            it.title.lowercase().contains(q) ||
                it.targetPid.contains(q) ||
                it.targetName.lowercase().contains(q) ||
                it.filename.lowercase().contains(q)
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, AccentTeal),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("🎬 赛尔计划高清大招影院（${allItems.size} 支）", fontWeight = FontWeight.Bold, fontSize = 15.sp, color = TextPrimary)
                        SmallBadge("已缓存 $dlCount/${allItems.size}", AccentTeal, Color(0x2214B8A6))
                    }
                    Text(
                        "仅内置轻量缩略图，点击任意大招即可通过国内免梯高速镜像（gh-proxy / jsDelivr / ghfast）按需下载单支 MP4 并校验 SHA-256，支持试看与多选精灵/皮肤一键绑定最新第五技能！",
                        fontSize = 11.5.sp,
                        color = TextSec,
                        lineHeight = 16.5.sp,
                    )
                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        placeholder = { Text("搜角色名或序号，如 雷伊 / 艾夏拉 / 蓓丽安特 / 4644", fontSize = 12.5.sp) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                        leadingIcon = { Icon(Icons.Default.Search, null, tint = TextSec) },
                        trailingIcon = {
                            if (query.isNotEmpty()) {
                                IconButton(onClick = { query = "" }) {
                                    Icon(Icons.Default.Close, null, tint = TextSec)
                                }
                            }
                        },
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(
                            selected = filterMode == "all",
                            onClick = { filterMode = "all" },
                            label = { Text("全部(${allItems.size})", fontSize = 11.5.sp) },
                        )
                        FilterChip(
                            selected = filterMode == "audio",
                            onClick = { filterMode = "audio" },
                            label = { Text("🔊 含原声($audCount)", fontSize = 11.5.sp) },
                        )
                        FilterChip(
                            selected = filterMode == "downloaded",
                            onClick = { filterMode = "downloaded" },
                            label = { Text("已下载($dlCount)", fontSize = 11.5.sp) },
                        )
                    }
                }
            }
        }

        val dlProg = vm.seerPlanDlProgress
        if (dlProg != null) {
            item {
                val frac = if (dlProg.totalBytes > 0L) (dlProg.downloadedBytes.toFloat() / dlProg.totalBytes.toFloat()).coerceIn(0f, 1f) else 0f
                val pct = (frac * 100f).toInt()
                val spd = if (dlProg.speedBytesPerSec > 0L) " · ${formatBytesCompact(dlProg.speedBytesPerSec)}/s" else ""
                Surface(
                    color = Color(0xFF102038),
                    shape = RoundedCornerShape(12.dp),
                    border = BorderStroke(1.dp, AccentTeal),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                "⬇️ 正在下载「${dlProg.title}」(${dlProg.nodeLabel})",
                                fontWeight = FontWeight.Bold,
                                fontSize = 12.5.sp,
                                color = Color.White,
                                modifier = Modifier.weight(1f),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            OutlinedButton(
                                onClick = { vm.cancelSeerPlanDownload() },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                                modifier = Modifier.height(28.dp),
                            ) {
                                Text("取消", fontSize = 11.sp, color = AccentDanger)
                            }
                        }
                        if (dlProg.totalBytes > 0L) {
                            LinearProgressIndicator(
                                progress = { frac },
                                color = AccentTeal,
                                modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(99.dp)),
                            )
                            Text(
                                "${formatBytesCompact(dlProg.downloadedBytes)} / ${formatBytesCompact(dlProg.totalBytes)} ($pct%)$spd",
                                fontSize = 11.sp,
                                fontFamily = FontFamily.Monospace,
                                color = TextSec,
                            )
                        } else {
                            LinearProgressIndicator(
                                color = AccentTeal,
                                modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(99.dp)),
                            )
                        }
                    }
                }
            }
        }

        items(filtered, key = { it.id }) { item ->
            val previewBmp = if (item.previewAssetPath.isNotEmpty()) rememberAssetBitmap(item.previewAssetPath) else null
            val mbText = "%.2f MB".format(item.sizeBytes / (1024.0 * 1024.0))
            val isThisDl = vm.seerPlanDlProgress?.itemId == item.id

            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (item.downloaded) AccentTeal else BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(160.dp)
                            .background(Color(0xFF0B1020))
                            .clickable {
                                if (item.downloaded) activeBindItem = item
                                else if (!isThisDl) vm.downloadSeerPlanVideo(item) { fresh -> activeBindItem = fresh }
                            },
                    ) {
                        if (previewBmp != null) {
                            Image(
                                bitmap = previewBmp.asImageBitmap(),
                                contentDescription = item.title,
                                contentScale = ContentScale.Crop,
                                modifier = Modifier.fillMaxSize(),
                            )
                        }
                        Surface(
                            color = Color(0xBB0B1020),
                            shape = RoundedCornerShape(99.dp),
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(8.dp),
                        ) {
                            Text(
                                if (item.downloaded) "✅ 已缓存" else "☁️ $mbText",
                                fontSize = 11.sp,
                                color = if (item.downloaded) Color(0xFF4ADE80) else Color(0xFF93C5FD),
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                            )
                        }
                    }

                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(item.title, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = TextPrimary)
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                            if (item.hasAudio) {
                                SmallBadge("🔊 含原声", AccentTeal, Color(0x2214B8A6))
                            }
                            SmallBadge("${item.duration}s · $mbText", TextSec, Color(0x1F94A3B8))
                            if (item.targetPid.isNotEmpty()) {
                                SmallBadge("#${item.targetPid}", Color(0xFF93C5FD), Color(0x223B82F6))
                            }
                        }
                        if (item.sourceNote.isNotEmpty()) {
                            Text(item.sourceNote, fontSize = 11.5.sp, color = AccentTeal, lineHeight = 16.sp)
                        }
                        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (item.downloaded) {
                                Button(
                                    onClick = { activeBindItem = item },
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Text("▶️ 试看 & 选精灵装入", fontSize = 12.5.sp)
                                }
                                OutlinedButton(onClick = { vm.deleteSeerPlanCache(item) }) {
                                    Icon(Icons.Default.Delete, null, tint = AccentDanger, modifier = Modifier.size(16.dp))
                                }
                            } else {
                                Button(
                                    onClick = { vm.downloadSeerPlanVideo(item) { fresh -> activeBindItem = fresh } },
                                    enabled = vm.seerPlanDlProgress == null,
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Text(if (isThisDl) "下载中..." else "⬇️ 国内直连下载 ($mbText) 并试看", fontSize = 12.5.sp)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    val modalItem = activeBindItem
    if (modalItem != null) {
        SeerPlanBindModalDialog(
            item = modalItem,
            vm = vm,
            onDismiss = { activeBindItem = null },
        )
    }
}

@Composable
private fun SeerPlanBindModalDialog(
    item: SeerPlanRepository.SeerPlanItem,
    vm: StudioViewModel,
    onDismiss: () -> Unit,
) {
    val autoPid = remember(item.id) {
        val n = item.targetPid.toIntOrNull() ?: 0
        if (n >= 2500) item.targetPid else ""
    }
    var targetPidsRaw by remember(item.id) { mutableStateOf(autoPid) }
    var skillProfile by remember(item.id) { mutableStateOf<AndroidSkinEngine.PetSkillProfile?>(null) }
    var selectedSkillId by remember(item.id) { mutableIntStateOf(0) }
    var skillMenuOpen by remember { mutableStateOf(false) }
    var seqMode by remember { mutableStateOf("__hit_tail__:auto") }
    var enableAudio by remember { mutableStateOf(true) }

    val parsedPids = remember(targetPidsRaw) {
        try {
            AndroidSkinEngine.parsePetIdList(targetPidsRaw)
        } catch (_: Throwable) {
            emptyList()
        }
    }

    LaunchedEffect(parsedPids, vm.gameValid) {
        if (vm.gameValid && parsedPids.size == 1) {
            val prof = vm.loadPetSkills(parsedPids.first())
            skillProfile = prof
            selectedSkillId = prof?.fifthSkillIds?.firstOrNull()
                ?: prof?.skills?.firstOrNull()?.id
                ?: 0
        } else {
            skillProfile = null
            selectedSkillId = 0
        }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .widthIn(max = 560.dp)
                .fillMaxWidth(0.94f)
                .heightIn(max = 760.dp),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, AccentTeal),
        ) {
            Column(
                modifier = Modifier
                    .verticalScroll(rememberScrollState())
                    .padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        "🎬 ${item.title} (${item.duration}s)",
                        fontWeight = FontWeight.ExtraBold,
                        fontSize = 15.sp,
                        color = TextPrimary,
                        modifier = Modifier.weight(1f),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, null, tint = TextSec)
                    }
                }

                // Native MP4 Preview Player
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(185.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(Color.Black),
                ) {
                    AndroidView(
                        factory = { ctx ->
                            VideoView(ctx).apply {
                                val mc = MediaController(ctx)
                                mc.setAnchorView(this)
                                setMediaController(mc)
                                setVideoPath(item.localFilePath)
                                setOnPreparedListener { mp ->
                                    mp.isLooping = true
                                    start()
                                }
                            }
                        },
                        modifier = Modifier.fillMaxSize(),
                    )
                }

                PetPickerField(
                    value = targetPidsRaw,
                    onValueChange = { targetPidsRaw = it },
                    label = "装到哪些精灵 / 皮肤身上（支持中文搜索与多选）",
                    placeholder = "搜索精灵或皮肤，如 雷伊 / 4911 / 1400588",
                    vm = vm,
                    multiSelect = true,
                    pickerTitle = "搜索并选择要装入大招的精灵/皮肤",
                )

                if (parsedPids.size > 1) {
                    Text(
                        "✨ 已多选 ${parsedPids.size} 只精灵，装入时将自动分别为每只识别最新第五技能！",
                        fontSize = 12.sp,
                        color = AccentTeal,
                    )
                } else {
                    val prof = skillProfile
                    if (prof != null && prof.skills.isNotEmpty()) {
                        val curSk = prof.skills.firstOrNull { it.id == selectedSkillId } ?: prof.skills.first()
                        Box(Modifier.fillMaxWidth()) {
                            OutlinedButton(
                                onClick = { skillMenuOpen = true },
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text(
                                    "${if (curSk.isFifth) "★第五 " else ""}#${curSk.id} ${curSk.name}（${curSk.categoryLabel} 威力${curSk.power}）▾",
                                    fontSize = 12.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            DropdownMenu(
                                expanded = skillMenuOpen,
                                onDismissRequest = { skillMenuOpen = false },
                            ) {
                                prof.skills.take(16).forEach { sk ->
                                    DropdownMenuItem(
                                        text = {
                                            Text(
                                                "${if (sk.isFifth) "[★第五] " else ""}#${sk.id} ${sk.name} (${sk.categoryLabel} 威力${sk.power})",
                                                fontSize = 12.5.sp,
                                            )
                                        },
                                        onClick = {
                                            selectedSkillId = sk.id
                                            skillMenuOpen = false
                                        },
                                    )
                                }
                            }
                        }
                    }
                }

                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf(
                        "__hit_tail__:auto" to "🎯 衔接命中收尾",
                        "__instant__" to "⚡ 极速出伤害",
                        "sa" to "🎬 完整收招",
                    ).forEach { (mode, lbl) ->
                        FilterChip(
                            selected = seqMode == mode,
                            onClick = { seqMode = mode },
                            label = { Text(lbl, fontSize = 11.sp, maxLines = 1) },
                            modifier = Modifier.weight(1f),
                        )
                    }
                }

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { enableAudio = !enableAudio },
                ) {
                    Checkbox(checked = enableAudio, onCheckedChange = { enableAudio = it })
                    Text("自动开启战斗视频直出声音（推荐）", fontSize = 12.sp, color = AccentTeal)
                }

                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = onDismiss, modifier = Modifier.weight(0.8f)) {
                        Text("取消")
                    }
                    Button(
                        onClick = {
                            vm.bindSeerPlanVideoToPets(
                                item = item,
                                petIdsRaw = targetPidsRaw,
                                singleSkillId = selectedSkillId,
                                sourceSeqMode = seqMode,
                                enableAudio = enableAudio,
                            )
                            onDismiss()
                        },
                        enabled = vm.gameValid && !vm.isBusy && parsedPids.isNotEmpty(),
                        modifier = Modifier.weight(1.4f),
                    ) {
                        Text("🚀 确认绑定大招", fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun PetVideosSpeedSubTab(vm: StudioViewModel) {
    val ctx = LocalContext.current
    var syncTimeline by remember { mutableStateOf(true) }
    var reencodeSmooth by remember { mutableStateOf(true) }
    var replaceTargetPid by remember { mutableStateOf<String?>(null) }

    // Arbitrary-pet HD MP4 skill ultimate binding state
    var bindPetPid by remember { mutableStateOf("") }
    var bindProfile by remember { mutableStateOf<AndroidSkinEngine.PetSkillProfile?>(null) }
    var bindSkillId by remember { mutableIntStateOf(0) }
    var bindSeqMode by remember { mutableStateOf("__hit_tail__:auto") }
    var bindEnableAudio by remember { mutableStateOf(true) }
    var bindSkillMenuOpen by remember { mutableStateOf(false) }

    LaunchedEffect(bindPetPid, vm.gameValid) {
        val clean = bindPetPid.trim()
        if (vm.gameValid && clean.isNotEmpty() && clean.all { it.isDigit() }) {
            val prof = vm.loadPetSkills(clean)
            bindProfile = prof
            bindSkillId = prof?.fifthSkillIds?.firstOrNull()
                ?: prof?.skills?.firstOrNull()?.id
                ?: 0
        } else {
            bindProfile = null
            bindSkillId = 0
        }
    }

    val legacyVideos = remember(vm.petVideos) {
        vm.petVideos.filter { it.isModified && kotlin.math.abs(it.speed - 1.0) >= 1e-3 && !it.reencoded }
    }

    val mp4Picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val pid = replaceTargetPid
        replaceTargetPid = null
        if (uri != null && pid != null) {
            vm.replacePetVideoFromUri(pid, uri)
        }
    }

    val bindMp4Picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null && bindPetPid.trim().isNotEmpty()) {
            val fn = resolveUriDisplayName(ctx, uri)
            vm.bindPetSkillVideoFromUri(
                targetPid = bindPetPid.trim(),
                skillId = bindSkillId,
                mp4Uri = uri,
                sourceSeqMode = bindSeqMode,
                enableAudio = bindEnableAudio,
                sourceLabel = fn,
            )
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Card 0: Battle Video Direct Audio + Arbitrary-Pet HD MP4 Skill Binding (synced with PC v1.6.1!)
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, AccentTeal),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("🎬 任意精灵绑定高清有声 MP4 大招", fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = TextPrimary)
                        SmallBadge(
                            if (vm.battleVideoAudioEnabled) "🔊 视频有声" else "🔇 官方静音",
                            if (vm.battleVideoAudioEnabled) Color(0xFF4ADE80) else AccentAmber,
                            if (vm.battleVideoAudioEnabled) Color(0x2210B981) else Color(0x22F59E0B),
                        )
                    }
                    Text(
                        "通过原生 moves_<技能ID> + event_video_ 机制，可给任意精灵或皮肤绑定全屏高清 MP4 技能演出（自动优先最新第五技能，支持跳过长前摇衔接命中收尾），并在「管理 → 已生效」一键撤销还原。",
                        fontSize = 11.5.sp,
                        color = TextSec,
                        lineHeight = 16.5.sp,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        FilledTonalButton(
                            onClick = { vm.setBattleVideoAudio(!vm.battleVideoAudioEnabled) },
                            enabled = vm.gameValid && !vm.isBusy,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(
                                if (vm.battleVideoAudioEnabled) "🔇 还原战斗视频官方静音" else "🔊 开启战斗视频直出声音（推荐）",
                                fontSize = 12.sp,
                            )
                        }
                    }

                    PetPickerField(
                        value = bindPetPid,
                        onValueChange = { bindPetPid = it },
                        label = "目标精灵 / 皮肤（自动识别最新第五技能）",
                        placeholder = "搜索中文名或序号，如 星光·艾欧丽娅 / 4911 / 1400588",
                        vm = vm,
                        multiSelect = false,
                        pickerTitle = "选择要绑定高清大招的精灵或皮肤",
                    )

                    val prof = bindProfile
                    if (prof != null && prof.skills.isNotEmpty()) {
                        val curSk = prof.skills.firstOrNull { it.id == bindSkillId } ?: prof.skills.first()
                        Box(Modifier.fillMaxWidth()) {
                            OutlinedButton(
                                onClick = { bindSkillMenuOpen = true },
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text(
                                    "${if (curSk.isFifth) "★第五 " else ""}#${curSk.id} ${curSk.name}（${curSk.categoryLabel} 威力${curSk.power}）▾",
                                    fontSize = 12.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            DropdownMenu(
                                expanded = bindSkillMenuOpen,
                                onDismissRequest = { bindSkillMenuOpen = false },
                            ) {
                                prof.skills.take(16).forEach { sk ->
                                    DropdownMenuItem(
                                        text = {
                                            Text(
                                                "${if (sk.isFifth) "[★第五] " else ""}#${sk.id} ${sk.name} (${sk.categoryLabel} 威力${sk.power})",
                                                fontSize = 12.5.sp,
                                            )
                                        },
                                        onClick = {
                                            bindSkillId = sk.id
                                            bindSkillMenuOpen = false
                                        },
                                    )
                                }
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        listOf(
                            "__hit_tail__:auto" to "🎯 衔接命中收尾",
                            "__instant__" to "⚡ 极速出伤害",
                            "sa" to "🎬 完整收招",
                        ).forEach { (mode, lbl) ->
                            val selected = bindSeqMode == mode
                            FilterChip(
                                selected = selected,
                                onClick = { bindSeqMode = mode },
                                label = { Text(lbl, fontSize = 11.sp, maxLines = 1) },
                                modifier = Modifier.weight(1f),
                            )
                        }
                    }

                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { bindEnableAudio = !bindEnableAudio },
                    ) {
                        Checkbox(checked = bindEnableAudio, onCheckedChange = { bindEnableAudio = it })
                        Text("绑定时自动开启战斗视频直出声音（推荐）", fontSize = 12.sp, color = AccentTeal)
                    }

                    Button(
                        onClick = { bindMp4Picker.launch(arrayOf("video/mp4", "video/*")) },
                        enabled = vm.gameValid && !vm.isBusy && bindPetPid.trim().isNotEmpty(),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Icon(Icons.Default.Movie, null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("📁 选择手机本地 MP4 并绑定大招", fontSize = 12.5.sp)
                    }
                }
            }
        }

        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("技能演出视频倍速（共 ${vm.petVideos.size} 支视频）", fontWeight = FontWeight.Bold, fontSize = 15.sp, color = TextPrimary)
                    Text(
                        "默认启用「流畅重编码（720p·30fps 真正抽帧 + moov 前置）」，彻底避免高倍速超帧导致安卓/模拟器卡顿、#4000 准备超时与残影；取消勾选则回退为零重编码无损改头。安卓端战斗演出视频为按需下载，未缓存项点击倍速或替换时会自动从官服 CDN 拉取原包并校验 MD5。",
                        fontSize = 12.sp,
                        color = TextSec,
                        lineHeight = 17.sp,
                    )
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(Color(0x1E14B8A6))
                            .clickable { syncTimeline = !syncTimeline }
                            .padding(horizontal = 8.dp, vertical = 4.dp),
                    ) {
                        Checkbox(checked = syncTimeline, onCheckedChange = { syncTimeline = it })
                        Text("同步加速 SkillTimeline 时间轴（推荐，彻底防播完卡顿）", fontSize = 12.sp, color = AccentTeal)
                    }
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(Color(0x1E38BDF8))
                            .clickable { reencodeSmooth = !reencodeSmooth }
                            .padding(horizontal = 8.dp, vertical = 4.dp),
                    ) {
                        Checkbox(checked = reencodeSmooth, onCheckedChange = { reencodeSmooth = it })
                        Text("流畅重编码（720p·30fps，彻底防安卓/模拟器卡顿与残影，推荐）", fontSize = 12.sp, color = Color(0xFF7DD3FC))
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        listOf(2.0 to "全员 2x", 3.0 to "全员 3x", 5.0 to "全员 5x", 1.0 to "全部 1x").forEach { (spd, lbl) ->
                            val isRestore = spd == 1.0
                            if (isRestore) {
                                OutlinedButton(
                                    onClick = { vm.setAllPetVideosSpeed(spd, syncTimeline, reencodeSmooth) },
                                    enabled = vm.gameValid && vm.petVideos.any { it.isModified } && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Text(lbl, fontSize = 11.5.sp, maxLines = 1)
                                }
                            } else {
                                FilledTonalButton(
                                    onClick = { vm.setAllPetVideosSpeed(spd, syncTimeline, reencodeSmooth) },
                                    enabled = vm.gameValid && vm.petVideos.isNotEmpty() && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Text(lbl, fontSize = 11.5.sp, maxLines = 1)
                                }
                            }
                        }
                    }
                }
            }
        }

        if (legacyVideos.isNotEmpty()) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgWarnBanner),
                    border = BorderStroke(1.dp, AccentAmber),
                    shape = RoundedCornerShape(14.dp),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(
                            "⚠️ 检测到 ${legacyVideos.size} 支旧版无损改头视频",
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp,
                            color = Color(0xFFFDE68A),
                        )
                        Text(
                            "游戏内当前仍是旧版 1080p 超帧改头包，在安卓/模拟器上容易卡顿或播不出。点击下方按钮按当前倍速一键重新转码为 720p·30fps 流畅版。",
                            fontSize = 12.sp,
                            color = Color(0xFFE5E7EB),
                            lineHeight = 17.sp,
                        )
                        Button(
                            onClick = { vm.upgradeLegacySpeedVideos() },
                            enabled = vm.gameValid && !vm.isBusy,
                            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFD97706)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(Icons.Default.Bolt, null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("⚡ 一键升级 ${legacyVideos.size} 支旧版视频为 720p·30fps 流畅重编码", fontSize = 12.sp)
                        }
                    }
                }
            }
        }

        if (vm.petVideos.isEmpty()) {
            item {
                Text(
                    if (!vm.gameValid) "请先前往「权限设置」完成授权以读取本地视频清单。"
                    else "本地暂未检测到技能或过场演出视频包。",
                    color = TextSec,
                    fontSize = 13.sp,
                    modifier = Modifier.padding(12.dp),
                )
            }
        } else {
            items(vm.petVideos, key = { it.pid }) { v ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, if (v.isModified) AccentTeal.copy(alpha = 0.6f) else BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(Modifier.weight(1f)) {
                                Text(
                                    "${v.name} #${v.pid}",
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 14.sp,
                                    color = TextPrimary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                Text(
                                    buildString {
                                        append(if (v.kind == "skilltimeline") "SkillTimeline 大招" else "专属过场视频")
                                        if (v.width > 0 && v.height > 0) append(" · ${v.width}×${v.height}")
                                        if (v.durationSec > 0) append(" · ${v.durationSec}s")
                                        append(" · ${v.sizeBytes / (1024 * 1024)} MB")
                                    },
                                    fontSize = 11.5.sp,
                                    color = TextSec,
                                )
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                if (v.isModified) {
                                    val spdStr = if (v.speed == v.speed.toInt().toDouble()) "${v.speed.toInt()}x" else "${v.speed}x"
                                    SmallBadge(if (v.speed != 1.0) spdStr else "已替换", AccentTeal, Color(0x2214B8A6))
                                    if (kotlin.math.abs(v.speed - 1.0) >= 1e-3) {
                                        if (v.reencoded) {
                                            SmallBadge("720p流畅", Color(0xFF38BDF8), Color(0x2238BDF8))
                                        } else {
                                            SmallBadge("旧版无损", AccentAmber, Color(0x22F59E0B))
                                        }
                                    }
                                }
                                when {
                                    v.cached -> SmallBadge("已缓存", Color(0xFF4ADE80), Color(0x224ADE80))
                                    v.shareCached -> SmallBadge("共享已缓存", AccentTeal, Color(0x2214B8A6))
                                    else -> SmallBadge("云端可拉取", AccentAmber, Color(0x22F59E0B))
                                }
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            listOf(1.0, 2.0, 3.0, 5.0).forEach { spd ->
                                val selected = v.isModified && kotlin.math.abs(v.speed - spd) < 0.05
                                val lbl = "${spd.toInt()}x"
                                if (selected) {
                                    Button(
                                        onClick = { vm.setPetVideoSpeed(v.pid, spd, syncTimeline, reencodeSmooth) },
                                        enabled = vm.gameValid && !vm.isBusy,
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                        modifier = Modifier.weight(1f),
                                    ) { Text(lbl, fontSize = 12.sp) }
                                } else {
                                    OutlinedButton(
                                        onClick = { vm.setPetVideoSpeed(v.pid, spd, syncTimeline, reencodeSmooth) },
                                        enabled = vm.gameValid && !vm.isBusy,
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                        modifier = Modifier.weight(1f),
                                    ) { Text(lbl, fontSize = 12.sp) }
                                }
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            FilledTonalButton(
                                onClick = {
                                    replaceTargetPid = v.pid
                                    mp4Picker.launch(arrayOf("video/mp4", "video/*"))
                                },
                                enabled = vm.gameValid && !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                                modifier = Modifier.weight(1f),
                            ) {
                                Icon(Icons.Default.VideoFile, null, modifier = Modifier.size(16.dp))
                                Spacer(Modifier.width(4.dp))
                                Text("替换 .mp4", fontSize = 12.sp)
                            }
                            if (!v.cached) {
                                OutlinedButton(
                                    onClick = { vm.cachePetVideo(v.pid) },
                                    enabled = vm.gameValid && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                ) {
                                    Text("拉取缓存", fontSize = 12.sp)
                                }
                            }
                            if (v.isModified) {
                                OutlinedButton(
                                    onClick = { vm.restorePetVideo(v.pid) },
                                    enabled = vm.gameValid && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                                ) {
                                    Text("还原原版", color = AccentDanger, fontSize = 12.sp)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SpecialCallSubTab(vm: StudioViewModel) {
    var targetPid by remember { mutableStateOf("") }
    var realId by remember { mutableStateOf("") }
    var transformId by remember { mutableStateOf("") }
    var syncHead by remember { mutableStateOf(true) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Card(
            colors = CardDefaults.cardColors(containerColor = Color(0xFF132238)),
            border = BorderStroke(1.dp, AccentTeal),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    SmallBadge("跨架构推荐", AccentTeal, Color(0x3314B8A6))
                    Text("帝皇之戎 #4950 → #1400871", fontWeight = FontWeight.ExtraBold, fontSize = 15.sp, color = Color.White)
                }
                Text(
                    "一键将原皮帝皇之戎（#4950）指向次世代皮肤「直至烈阳升起·帝皇之戎」（#1400871 / 变形后 #2900871），自动同步变身表、双形态头像与 5 条 SkillTimeline 演出路由入口，变形前（表哥）与变形后（表姐）均可完整播放动作与 1080p 演出视频。",
                    fontSize = 12.2.sp,
                    color = TextSec,
                    lineHeight = 18.sp,
                )
                Button(
                    onClick = { vm.applyPreset4950To1400871() },
                    enabled = vm.gameValid && !vm.isBusy,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.Bolt, null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("一键应用 #4950 → #1400871")
                }
            }
        }

        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("通用多形态改调用", fontWeight = FontWeight.Bold, fontSize = 15.sp, color = TextPrimary)
                Text(
                    "修改 ConfigPackage/monsters.bytes 中的 RealId 与 Transform 字段，若目标精灵缺少同名 SkillTimeline Effects 包，将自动注入演出路由别名。",
                    fontSize = 12.sp,
                    color = TextSec,
                    lineHeight = 17.sp,
                )
                PetPickerField(
                    value = targetPid,
                    onValueChange = { targetPid = it },
                    label = "目标精灵（如 4950）",
                    placeholder = "点右侧搜名称或输序号",
                    vm = vm,
                    multiSelect = false,
                    pickerTitle = "选择要改调用的目标精灵",
                )
                PetPickerField(
                    value = realId,
                    onValueChange = { realId = it },
                    label = "借用本体模型 RealId（如 1400871）",
                    placeholder = "点右侧搜名称或输序号",
                    vm = vm,
                    multiSelect = false,
                    pickerTitle = "选择要借用的本体模型",
                )
                PetPickerField(
                    value = transformId,
                    onValueChange = { transformId = it },
                    label = "借用变形模型 Transform（可选，如 2900871）",
                    placeholder = "无变形可留空",
                    vm = vm,
                    multiSelect = false,
                    pickerTitle = "选择要借用的变形后模型（可选）",
                    defaultFilter = "transform",
                )
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.clickable { syncHead = !syncHead },
                ) {
                    Checkbox(checked = syncHead, onCheckedChange = { syncHead = it })
                    Text("同步替换本体头像", fontSize = 13.sp, color = TextPrimary)
                }
                Button(
                    onClick = { vm.applyCustomSpecialCall(targetPid, realId, transformId, syncHead) },
                    enabled = vm.gameValid && targetPid.isNotBlank() && realId.isNotBlank() && !vm.isBusy,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.Tune, null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("写入多形态改调用")
                }
            }
        }
    }
}

@Composable
private fun CustomImportSubTab(vm: StudioViewModel) {
    var headPid by remember { mutableStateOf("") }
    var atlasPid by remember { mutableStateOf("") }
    var cropGalleryUri by remember { mutableStateOf<Uri?>(null) }
    var showHeadCropDialog by remember { mutableStateOf(false) }

    val headPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) {
            cropGalleryUri = uri
            showHeadCropDialog = true
        }
    }
    val atlasPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) vm.applyCustomAtlasFromUri(atlasPid, uri)
    }
    val firstHeadTarget = remember(headPid) {
        headPid.trim()
            .split(Regex("[\\s,，;；/]+"))
            .map { it.removePrefix("#").trim() }
            .firstOrNull { it.isNotEmpty() && it.all(Char::isDigit) }
            .orEmpty()
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("1. 自定义 PNG/JPG 头像裁切与注入", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Text(
                    "支持相册选图、官方头像与实机模型缩略图自由切换，像 QQ 头像一样双指缩放拖动微调构图，自动编码为 200×200 原生 ASTC_6x6 写回（不改动当前模型）。",
                    fontSize = 12.5.sp,
                    color = TextSec,
                )
                PetPickerField(
                    value = headPid,
                    onValueChange = { headPid = it },
                    label = "目标精灵（支持多选批量写入头像）",
                    placeholder = "点右侧「选多只」搜中文名，如 4422",
                    vm = vm,
                    multiSelect = true,
                    pickerTitle = "选择要写入自定义头像的精灵（可多选）",
                    defaultFilter = "cached",
                )
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = {
                            if (headPid.trim().isEmpty()) return@Button
                            headPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                        },
                        enabled = vm.gameValid && headPid.isNotBlank() && !vm.isBusy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(Icons.Default.Image, null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("📷 相册选图裁切", fontSize = 12.sp)
                    }
                    FilledTonalButton(
                        onClick = {
                            cropGalleryUri = null
                            showHeadCropDialog = true
                        },
                        enabled = vm.gameValid && headPid.isNotBlank() && !vm.isBusy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("✂️ 官方/模型微调", fontSize = 12.sp)
                    }
                }
            }
        }

        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("2. 自制高清图集 PNG 一键回填", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Text(
                    "导入在 PC 版 SeerSkin Studio 或 PS 中修改好的整张图集 PNG，自动多核回编为安卓 ASTC_5x5 写入模型包。",
                    fontSize = 12.5.sp,
                    color = TextSec,
                )
                PetPickerField(
                    value = atlasPid,
                    onValueChange = { atlasPid = it },
                    label = "目标精灵（支持多选批量回填图集）",
                    placeholder = "点右侧「选多只」搜中文名，如 4468",
                    vm = vm,
                    multiSelect = true,
                    pickerTitle = "选择要回填自定义图集的精灵（可多选）",
                    defaultFilter = "cached",
                )
                Button(
                    onClick = {
                        if (atlasPid.trim().isEmpty()) return@Button
                        atlasPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                    },
                    enabled = vm.gameValid && atlasPid.isNotBlank() && !vm.isBusy,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.UploadFile, null)
                    Spacer(Modifier.width(6.dp))
                    Text("从相册/文件选择图集 PNG 并回填")
                }
            }
        }
    }

    if (showHeadCropDialog && headPid.isNotBlank()) {
        AvatarCropDialog(
            title = "✂️ 裁切并写入 200×200 头像",
            targetPid = firstHeadTarget,
            vm = vm,
            initialGalleryUri = cropGalleryUri,
            confirmLabel = "✅ 写入 200×200 头像",
            onConfirm = { cropped ->
                showHeadCropDialog = false
                cropGalleryUri = null
                vm.updatePetHeadOnly(headPid, cropped)
                cropped.recycle()
            },
            onDismiss = {
                showHeadCropDialog = false
                cropGalleryUri = null
            },
        )
    }
}

@Composable
private fun BuiltinAuthorSkinsSubTab(vm: StudioViewModel) {
    var syncHead by remember { mutableStateOf(true) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    "由 Minakami佑栖 × 哈基米 (Gemini) 联合制作，基于你手机官方原包无损合成高清 ASTC 贴图。",
                    fontSize = 12.sp,
                    color = TextSec,
                    modifier = Modifier.weight(1f),
                )
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.clickable { syncHead = !syncHead },
                ) {
                    Checkbox(checked = syncHead, onCheckedChange = { syncHead = it })
                    Text("换头像", fontSize = 12.sp)
                }
            }
        }

        items(vm.builtinSkins, key = { it.id }) { sk ->
            val previewBmp = rememberAssetBitmap("builtin_skins/${sk.id}/preview.png")
            val headBmp = rememberAssetBitmap("builtin_skins/${sk.id}/head.png")

            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(230.dp)
                            .clipToBounds()
                            .background(Color(0xFF121928)),
                    ) {
                        if (previewBmp != null) {
                            Image(
                                bitmap = previewBmp.asImageBitmap(),
                                contentDescription = sk.title,
                                contentScale = ContentScale.Fit,
                                modifier = Modifier.fillMaxSize(),
                            )
                        }
                        if (headBmp != null) {
                            Image(
                                bitmap = headBmp.asImageBitmap(),
                                contentDescription = "专属头像",
                                contentScale = ContentScale.Crop,
                                modifier = Modifier
                                    .align(Alignment.TopStart)
                                    .padding(10.dp)
                                    .size(46.dp)
                                    .clip(RoundedCornerShape(10.dp))
                                    .border(1.5.dp, Color.White.copy(alpha = 0.85f), RoundedCornerShape(10.dp)),
                            )
                        }
                        Surface(
                            color = Color(0xCC0C121E),
                            shape = RoundedCornerShape(99.dp),
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(10.dp),
                        ) {
                            Text(
                                if (sk.cached) "✅ 本地已缓存" else "⚠️ 需先在图鉴查看",
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                color = if (sk.cached) Color(0xFF4ADE80) else AccentAmber,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                            )
                        }
                    }

                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(sk.title, fontWeight = FontWeight.ExtraBold, fontSize = 15.5.sp, color = TextPrimary)
                            Text("#${sk.pid}", fontSize = 12.sp, color = TextSec, fontFamily = FontFamily.Monospace)
                        }
                        Text(
                            "对应原精灵：${sk.petName} · 精修 ${sk.patchCount} 个部件",
                            fontSize = 12.sp,
                            color = TextSec,
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            sk.tags.forEach { t -> SmallBadge(t, AccentTeal, Color(0x2214B8A6)) }
                        }
                        Text(sk.desc, fontSize = 12.5.sp, color = TextSec, lineHeight = 18.sp)
                        Spacer(Modifier.height(4.dp))
                        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(
                                onClick = { vm.openBuiltinSkinCompare(sk) },
                                enabled = vm.gameValid && !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                            ) {
                                Text("↔️ 对比原版", fontSize = 12.sp)
                            }
                            Button(
                                onClick = { vm.applyBuiltinSkin(sk.id, sk.title, syncHead) },
                                enabled = vm.gameValid && !vm.isBusy,
                                modifier = Modifier.weight(1f),
                            ) {
                                Icon(Icons.Default.AutoFixHigh, null, modifier = Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("✨ 一键生效进游戏")
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ActiveSwapsTab(vm: StudioViewModel) {
    val grouped = remember(vm.activeSwaps) {
        vm.activeSwaps.groupBy {
            AndroidSkinEngine.statusKey(it.targetPid, it.kind == "pet_video")
        }.entries.toList()
    }
    val inactiveCount = remember(vm.liveStatusMap, grouped) {
        grouped.count { (k, _) -> vm.liveStatusMap[k]?.live == false }
    }
    var editAvatarPid by remember { mutableStateOf<String?>(null) }
    var rescueHeadPid by remember { mutableStateOf("") }

    LaunchedEffect(Unit) {
        vm.refreshProfiles()
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // v2.0.0 Multi-profile one-tap loadout switcher (with built-in Clean Official slot)
        item {
            com.minakami.seerskin.core.ProfileSwitcherCard(
                profiles = vm.profileSlots,
                busy = vm.isBusy || !vm.gameValid,
                activeProfileId = vm.activeProfileId,
                onSaveCurrent = { name, note, overwriteId -> vm.saveCurrentProfile(name, note, overwriteId) },
                onSwitch = { slot -> vm.switchProfile(slot.id) },
                onRename = { id, newName -> vm.renameProfile(id, newName) },
                onShare = { slot -> vm.shareProfile(slot.id) },
                onDelete = { slot -> vm.deleteProfile(slot.id) },
            )
        }

        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, AccentTeal),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("🩺 残留头像急救箱（联网拉取官服纯净原版）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPrimary)
                    Text(
                        "专治旧版本/重装软件后某只精灵“模型已还原但头像换不回来”。支持单只精准恢复（保留其他精灵换肤头像）或一键重置全部偏离官方的头像合包。",
                        fontSize = 11.5.sp,
                        color = TextSec,
                        lineHeight = 16.sp,
                    )
                    PetPickerField(
                        value = rescueHeadPid,
                        onValueChange = { rescueHeadPid = it },
                        label = "要恢复官方头像的精灵 / 皮肤",
                        placeholder = "搜中文名或序号，如 圣瞳缪斯 / 3465 / 1400487",
                        vm = vm,
                        multiSelect = false,
                        pickerTitle = "选择要恢复官服原版头像的精灵或皮肤",
                    )
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = { vm.restoreOfficialHead(rescueHeadPid.trim()) },
                            enabled = vm.gameValid && !vm.isBusy && rescueHeadPid.trim().isNotEmpty(),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("↩️ 恢复该只头像", fontSize = 12.sp, maxLines = 1)
                        }
                        OutlinedButton(
                            onClick = { vm.repairAllHeadBundles() },
                            enabled = vm.gameValid && !vm.isBusy,
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("🧹 恢复全部头像包", fontSize = 12.sp, color = AccentDanger, maxLines = 1)
                        }
                    }
                }
            }
        }

        // Cross-platform .seerskin Theme Share Pack card (PC <-> Android)
        item {
            val ctx = LocalContext.current
            var showExportDialog by remember { mutableStateOf(false) }
            var exportName by remember { mutableStateOf("我的SeerSkin主题包") }
            var exportAuthor by remember { mutableStateOf("") }
            val themePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
                if (uri != null) vm.importThemePackFromUri(uri)
            }
            if (showExportDialog) {
                AlertDialog(
                    onDismissRequest = { showExportDialog = false },
                    title = { Text("📤 导出 .seerskin 主题分享包", fontWeight = FontWeight.Bold, fontSize = 15.sp) },
                    text = {
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(
                                "仅打包当前生效的换肤配方、P5R 结算框、动态装扮、刻印品质与自定义壁纸（不含游戏原包），PC 与安卓完全互通！",
                                fontSize = 12.sp,
                                color = TextSec,
                            )
                            OutlinedTextField(
                                value = exportName,
                                onValueChange = { exportName = it },
                                label = { Text("主题包名称") },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                            OutlinedTextField(
                                value = exportAuthor,
                                onValueChange = { exportAuthor = it },
                                label = { Text("作者署名（选填）") },
                                singleLine = true,
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    },
                    confirmButton = {
                        Button(
                            onClick = {
                                showExportDialog = false
                                vm.exportThemePack(exportName, exportAuthor) { file, _ ->
                                    try {
                                        val uri = androidx.core.content.FileProvider.getUriForFile(
                                            ctx,
                                            "${ctx.packageName}.fileprovider",
                                            file,
                                        )
                                        val share = android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                                            type = "application/octet-stream"
                                            putExtra(android.content.Intent.EXTRA_STREAM, uri)
                                            putExtra(android.content.Intent.EXTRA_SUBJECT, file.name)
                                            addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                        }
                                        ctx.startActivity(android.content.Intent.createChooser(share, "分享 .seerskin 主题包"))
                                    } catch (_: Throwable) {
                                    }
                                }
                            },
                        ) { Text("导出并分享") }
                    },
                    dismissButton = { TextButton(onClick = { showExportDialog = false }) { Text("取消") } },
                )
            }
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.5f)),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("📦 .seerskin 整套主题分享包（PC ↔ 手机互通）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPrimary)
                    Text(
                        "一键将整套换肤、P5R 结算框、动态装扮与壁纸打包发群，好友导入后 3 秒整套换装！",
                        fontSize = 11.5.sp,
                        color = TextSec,
                    )
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilledTonalButton(
                            onClick = { showExportDialog = true },
                            enabled = vm.gameValid && !vm.isBusy,
                            modifier = Modifier.weight(1f),
                        ) { Text("📤 导出并分享", fontSize = 12.sp, maxLines = 1) }
                        Button(
                            onClick = { themePicker.launch(arrayOf("*/*")) },
                            enabled = vm.gameValid && !vm.isBusy,
                            modifier = Modifier.weight(1f),
                        ) { Text("📥 导入主题包", fontSize = 12.sp, maxLines = 1) }
                    }
                }
            }
        }

        item {
            val modeInactiveCount = vm.activeModes.count { vm.modeLiveStatusMap[it.id] == false }
            val totalInactive = inactiveCount + modeInactiveCount
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("当前已生效修改（${grouped.size} 项精灵 + ${vm.activeModes.size} 项装扮/模式）", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    FilledTonalButton(
                        onClick = { vm.reloadAllInactive() },
                        enabled = vm.gameValid && totalInactive > 0 && !vm.isBusy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(Icons.Default.Refresh, null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(4.dp))
                        Text(if (totalInactive > 0) "一键重载全部失效 ($totalInactive)" else "全部生效中", fontSize = 12.sp)
                    }
                    Button(
                        onClick = { vm.restoreAll() },
                        enabled = vm.gameValid && vm.activeSwaps.isNotEmpty() && !vm.isBusy,
                        colors = ButtonDefaults.buttonColors(containerColor = AccentDanger),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("↩️ 一键全部还原", fontSize = 12.sp)
                    }
                }
            }
        }

        if (grouped.isEmpty()) {
            item {
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                ) {
                    Text(
                        "当前没有正在生效的换肤记录（全部为官方原版状态）。",
                        color = TextSec,
                        fontSize = 13.sp,
                        modifier = Modifier.padding(16.dp),
                    )
                }
            }
        } else {
            items(grouped, key = { it.key }) { (gKey, recs) ->
                val first = recs.first()
                val isVideo = first.kind == "pet_video"
                val isBattleAudio = first.kind == "battle_audio"
                val pid = first.targetPid
                val live = vm.liveStatusMap[gKey]
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, if (live?.live == false) AccentAmber else BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(Modifier.weight(1f)) {
                                Text(
                                    when {
                                        isBattleAudio -> "🔊 战斗视频直出声音（game_ui_battle）"
                                        isVideo -> "🎬 #$pid ${vm.engine.getPetName(pid)} ← ${first.skinLabel}"
                                        else -> "#$pid ${vm.engine.getPetName(pid)} ← ${first.skinLabel}"
                                    },
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 13.5.sp,
                                    color = TextPrimary,
                                )
                                Text(
                                    "影响包：${recs.map { it.pkg }.distinct().joinToString(", ")} · ${first.time}",
                                    fontSize = 11.5.sp,
                                    color = TextSec,
                                )
                            }
                            if (live != null) {
                                SmallBadge(
                                    if (live.live) "已生效" else "需重载",
                                    if (live.live) Color(0xFF4ADE80) else AccentAmber,
                                    if (live.live) Color(0x224ADE80) else Color(0x22F59E0B),
                                )
                            }
                        }
                        if (live != null && !live.live) {
                            Text("原因：${live.reason}", fontSize = 11.5.sp, color = AccentAmber)
                        }
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.End,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            if (!isVideo && !isBattleAudio) {
                                OutlinedButton(
                                    onClick = {
                                        vm.openPetSwapCompare(
                                            targetPid = pid,
                                            targetName = vm.engine.getPetName(pid),
                                            skinLabel = first.skinLabel,
                                        )
                                    },
                                    enabled = vm.gameValid && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                ) {
                                    Text("↔️ 对比", fontSize = 11.5.sp)
                                }
                                Spacer(Modifier.width(6.dp))
                                FilledTonalButton(
                                    onClick = { editAvatarPid = pid },
                                    enabled = vm.gameValid && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                ) {
                                    Text("🖼️ 改头像", fontSize = 12.sp)
                                }
                                Spacer(Modifier.width(6.dp))
                            }
                            OutlinedButton(
                                onClick = { vm.reloadOne(pid, isVideo) },
                                enabled = vm.gameValid && !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) {
                                Text("🔄 重载", fontSize = 12.sp)
                            }
                            Spacer(Modifier.width(6.dp))
                            OutlinedButton(
                                onClick = { vm.restoreOne(pid, isVideo) },
                                enabled = vm.gameValid && !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) {
                                Text("还原", color = AccentDanger, fontSize = 12.sp)
                            }
                        }
                    }
                }
            }
        }

        if (vm.activeModes.isNotEmpty()) {
            item {
                val modeBadCnt = vm.activeModes.count { vm.modeLiveStatusMap[it.id] == false }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("🎨 装扮 / 🍡 苏摩 / 🃏 群星牌已生效（${vm.activeModes.size} 项）", fontWeight = FontWeight.Bold, fontSize = 14.sp, color = AccentPurple, modifier = Modifier.weight(1f))
                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        if (modeBadCnt > 0) {
                            TextButton(
                                enabled = vm.gameValid && !vm.isBusy,
                                onClick = { vm.reloadAllInactiveModes() },
                            ) { Text("🔄 重施($modeBadCnt)", color = AccentTeal, fontSize = 12.sp) }
                        }
                        TextButton(
                            enabled = vm.gameValid && !vm.isBusy,
                            onClick = { vm.restoreAllModes() },
                        ) { Text("↩️ 全部还原", color = AccentDanger, fontSize = 12.sp) }
                    }
                }
            }
            items(vm.activeModes, key = { it.id }) { m ->
                val isLive = vm.modeLiveStatusMap[m.id] != false
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, if (isLive) BorderBlue else AccentAmber),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(m.label, fontWeight = FontWeight.Bold, fontSize = 13.sp, color = TextPrimary)
                            Text("${m.detail} · ${m.timestamp}", fontSize = 11.sp, color = TextSec)
                        }
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            SmallBadge(
                                if (isLive) "生效中" else "待重施",
                                if (isLive) Color(0xFF4ADE80) else AccentAmber,
                                if (isLive) Color(0x224ADE80) else Color(0x22F59E0B),
                            )
                            if (!isLive) {
                                FilledTonalButton(
                                    enabled = vm.gameValid && !vm.isBusy,
                                    onClick = { vm.reloadModeRecord(m.id) },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                ) { Text("🔄 重施", fontSize = 11.5.sp) }
                            }
                            OutlinedButton(
                                enabled = vm.gameValid && !vm.isBusy,
                                onClick = { vm.restoreModeRecord(m.id) },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) { Text("还原", color = AccentDanger, fontSize = 11.5.sp) }
                        }
                    }
                }
            }
        }

        item {
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = BgElev),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(12.dp),
            ) {
                Column(Modifier.padding(12.dp)) {
                    Text("📟 运行日志（${vm.logs.size} 条）", fontWeight = FontWeight.Bold, fontSize = 13.sp, color = TextSec)
                    Spacer(Modifier.height(6.dp))
                    vm.logs.takeLast(40).reversed().forEach { line ->
                        Text(
                            line,
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.sp,
                            color = TextSec,
                            lineHeight = 16.sp,
                        )
                    }
                }
            }
        }
    }

    val activeAvatarPid = editAvatarPid
    if (activeAvatarPid != null) {
        AvatarCropDialog(
            title = "🖼️ 单独改头像 · #$activeAvatarPid ${vm.engine.getPetName(activeAvatarPid)}",
            targetPid = activeAvatarPid,
            vm = vm,
            confirmLabel = "✅ 仅更新头像（保留当前模型）",
            onConfirm = { cropped ->
                editAvatarPid = null
                vm.updatePetHeadOnly(activeAvatarPid, cropped)
                cropped.recycle()
            },
            onDismiss = { editAvatarPid = null },
        )
    }
}

@Composable
private fun AppUpdateSettingsCard(vm: StudioViewModel) {
    val ctx = LocalContext.current
    val info = vm.updateInfo
    val dl = vm.updateDownloadProgress
    val hasUpd = info != null && info.ok && info.hasUpdate

    fun openExternalUrl(url: String) {
        if (url.isBlank()) return
        try {
            ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            })
        } catch (t: Throwable) {
            vm.showSnack("无法打开链接：${t.message}")
        }
    }

    Card(
        colors = CardDefaults.cardColors(containerColor = BgCard),
        border = BorderStroke(1.dp, if (hasUpd) Color(0xFF10B981) else BorderBlue),
        shape = RoundedCornerShape(14.dp),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    modifier = Modifier.weight(1f),
                ) {
                    Text("🔄 软件版本与在线更新", fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = TextPrimary)
                    SmallBadge("v${BuildConfig.VERSION_NAME}", AccentTeal, Color(0x2214B8A6))
                }
                Button(
                    onClick = { vm.checkForAppUpdate(silent = false) },
                    enabled = !vm.updateChecking,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    modifier = Modifier.height(34.dp),
                ) {
                    Text(if (vm.updateChecking) "检测中..." else "🔍 检查更新", fontSize = 12.sp)
                }
            }

            Text(
                "优先走国内免梯镜像（gh-proxy / jsDelivr / ghfast）检测与高速下载新版 APK，绝不强制更新，随时可按需来此处更新。",
                fontSize = 11.5.sp,
                color = TextSec,
                lineHeight = 16.sp,
            )

            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { vm.setAutoCheckUpdateEnabled(!vm.autoCheckUpdate) },
            ) {
                Checkbox(
                    checked = vm.autoCheckUpdate,
                    onCheckedChange = { vm.setAutoCheckUpdateEnabled(it) },
                )
                Text(
                    "启动时静默检测新版本（仅在公告与设置页温和提醒，不强制）",
                    fontSize = 12.sp,
                    color = TextSec,
                )
            }

            Surface(
                color = BgElev,
                shape = RoundedCornerShape(10.dp),
                border = BorderStroke(1.dp, BorderBlue),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    when {
                        info == null -> {
                            Text("点击右上角「🔍 检查更新」即可查询线上最新版本与更新日志。", fontSize = 12.sp, color = TextSec)
                        }
                        !info.ok -> {
                            Text("暂未连上更新节点：${info.error}", fontSize = 12.sp, color = AccentAmber)
                            OutlinedButton(
                                onClick = { openExternalUrl("https://github.com/MinakamiYuqi/SeerSkin-Studio/releases") },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) {
                                Text("🔗 浏览器查看 GitHub Releases", fontSize = 12.sp)
                            }
                        }
                        info.hasUpdate -> {
                            val sizeTxt = if (info.apkSize > 0L) " · 约 ${formatBytesCompact(info.apkSize)}" else ""
                            Text(
                                "✨ 发现新版本 v${info.latestVersion}${if (info.releasedAt.isNotEmpty()) "（${info.releasedAt}）" else ""}$sizeTxt",
                                fontWeight = FontWeight.Bold,
                                fontSize = 13.sp,
                                color = Color(0xFF6EE7B7),
                            )
                            Text(
                                "检测节点：${info.sourceLabel} · ${info.checkedAt}",
                                fontSize = 11.sp,
                                color = TextSec,
                            )
                            info.highlights.take(5).forEach { hl ->
                                Text("• $hl", fontSize = 12.sp, color = TextPrimary, lineHeight = 17.sp)
                            }
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Button(
                                    onClick = { vm.startAppUpdateDownload() },
                                    enabled = dl?.state != "downloading",
                                    modifier = Modifier.weight(1.25f),
                                ) {
                                    Text("⬇️ 国内高速直连下载 APK", fontSize = 12.sp, maxLines = 1)
                                }
                                val cnUrl = info.downloadMirrors.firstOrNull()?.url ?: info.releaseUrl
                                OutlinedButton(
                                    onClick = { openExternalUrl(cnUrl) },
                                    modifier = Modifier.weight(0.85f),
                                ) {
                                    Text("🌐 浏览器下", fontSize = 12.sp, maxLines = 1)
                                }
                            }
                            OutlinedButton(
                                onClick = { openExternalUrl(info.releaseUrl) },
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text("🔗 查看 GitHub Release 详情", fontSize = 12.sp)
                            }
                        }
                        else -> {
                            Text(
                                "🟢 当前已是最新版本 v${info.currentVersion}",
                                fontWeight = FontWeight.Bold,
                                fontSize = 13.sp,
                                color = Color(0xFF4ADE80),
                            )
                            Text(
                                "线上最新版：v${info.latestVersion} · 检测节点：${info.sourceLabel} · ${info.checkedAt}",
                                fontSize = 11.sp,
                                color = TextSec,
                            )
                            OutlinedButton(
                                onClick = { openExternalUrl(info.releaseUrl) },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) {
                                Text("🔗 查看仓库更新日志", fontSize = 12.sp)
                            }
                        }
                    }
                }
            }

            if (dl != null && dl.state != "idle") {
                Surface(
                    color = Color(0x1E14B8A6),
                    shape = RoundedCornerShape(10.dp),
                    border = BorderStroke(1.dp, Color(0x5514B8A6)),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        when (dl.state) {
                            "downloading" -> {
                                val frac = if (dl.totalBytes > 0L) (dl.downloadedBytes.toFloat() / dl.totalBytes.toFloat()).coerceIn(0f, 1f) else 0f
                                val pct = (frac * 100f).toInt()
                                val spd = if (dl.speedBytesPerSec > 0L) " · ${formatBytesCompact(dl.speedBytesPerSec)}/s" else ""
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text(
                                        "⬇️ 下载中 v${dl.version} (${dl.nodeLabel})",
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 12.sp,
                                        color = TextPrimary,
                                        modifier = Modifier.weight(1f),
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                    OutlinedButton(
                                        onClick = { vm.cancelAppUpdateDownload() },
                                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                                        modifier = Modifier.height(28.dp),
                                    ) {
                                        Text("取消", fontSize = 11.sp, color = AccentDanger)
                                    }
                                }
                                if (dl.totalBytes > 0L) {
                                    LinearProgressIndicator(
                                        progress = { frac },
                                        color = AccentTeal,
                                        modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(99.dp)),
                                    )
                                    Text(
                                        "${formatBytesCompact(dl.downloadedBytes)} / ${formatBytesCompact(dl.totalBytes)} ($pct%)$spd",
                                        fontSize = 11.sp,
                                        fontFamily = FontFamily.Monospace,
                                        color = TextSec,
                                    )
                                } else {
                                    LinearProgressIndicator(
                                        color = AccentTeal,
                                        modifier = Modifier.fillMaxWidth().height(6.dp).clip(RoundedCornerShape(99.dp)),
                                    )
                                    Text("${formatBytesCompact(dl.downloadedBytes)}$spd", fontSize = 11.sp, color = TextSec)
                                }
                            }
                            "done" -> {
                                val shaTxt = if (dl.sha256Verified) "（SHA-256 校验通过）" else ""
                                Text(
                                    "✅ 新版 v${dl.version} APK 下载完成$shaTxt",
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 12.5.sp,
                                    color = Color(0xFF4ADE80),
                                )
                                Button(
                                    onClick = {
                                        try {
                                            val f = java.io.File(dl.savedPath)
                                            if (f.isFile) {
                                                ctx.startActivity(AppUpdater.buildInstallIntent(ctx, f))
                                            } else {
                                                vm.showSnack("安装包文件不存在，请重新下载")
                                            }
                                        } catch (t: Throwable) {
                                            vm.showSnack("调起安装失败：${t.message}")
                                        }
                                    },
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text("📲 一键安装新版 APK", fontSize = 13.sp)
                                }
                            }
                            "cancelled" -> {
                                Text("已取消下载", fontSize = 12.sp, color = TextSec)
                            }
                            "error" -> {
                                Text("❌ 下载失败：${dl.error}", fontSize = 12.sp, color = AccentDanger)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SettingsAuthTab(vm: StudioViewModel) {
    val ctx = LocalContext.current
    var pairPort by remember { mutableStateOf("") }
    var pairCode by remember { mutableStateOf("") }
    var connectPort by remember { mutableStateOf("") }
    val bannerBmp = rememberAssetBitmap("notice_banner.jpg")

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // Author & Banner card
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(155.dp),
            ) {
                if (bannerBmp != null) {
                    Image(
                        bitmap = bannerBmp.asImageBitmap(),
                        contentDescription = "哈基米横幅",
                        contentScale = ContentScale.Crop,
                        modifier = Modifier.fillMaxSize(),
                    )
                }
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(
                            Brush.horizontalGradient(
                                0.0f to Color(0xEE0A0F1E),
                                0.6f to Color(0x990A0F1E),
                                1.0f to Color(0x180A0F1E),
                            )
                        )
                        .padding(14.dp),
                    contentAlignment = Alignment.CenterStart,
                ) {
                    Column {
                        Text("SeerSkin Studio Android v${BuildConfig.VERSION_NAME}", color = Color(0xFF93C5FD), fontSize = 11.sp, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.height(4.dp))
                        Text("Minakami佑栖 × 哈基米 (Gemini)", color = Color.White, fontSize = 16.sp, fontWeight = FontWeight.ExtraBold)
                        Spacer(Modifier.height(8.dp))
                        FilledTonalButton(onClick = { vm.showNoticeDialog = true }) {
                            Text("📢 查看欢迎公告", fontSize = 12.sp)
                        }
                    }
                }
            }
        }

        // Theme mode switcher card (Dark / Light / Follow System)
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("🎨 界面外观主题（深色 / 浅色模式）", fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = TextPrimary)
                Text(
                    "也可随时点击软件右上角 ☀️ / 🌙 图标一键秒切，偏好将自动保存。",
                    fontSize = 11.5.sp,
                    color = TextSec,
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    ThemeMode.entries.forEach { m ->
                        FilterChip(
                            selected = vm.themeMode == m,
                            onClick = { vm.updateThemeMode(m) },
                            label = { Text(m.label, fontSize = 12.sp, maxLines = 1) },
                            modifier = Modifier.weight(1f),
                        )
                    }
                }
            }
        }

        // Online App Update card (China-direct mirror priority, non-forcing)
        AppUpdateSettingsCard(vm = vm)

        // Current status card
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("当前权限与游戏状态", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Text("• 权限通道：${vm.storageMode.label}", fontSize = 13.sp, color = if (vm.storageMode != StorageBridge.Mode.NONE) Color(0xFF4ADE80) else AccentAmber)
                Text("• 目标包名：${StorageBridge.GAME_PKG}", fontSize = 12.5.sp, color = TextSec)
                Text("• 目录检测：${if (vm.gameValid) "✅ 已定位 YooAsset 缓存（${vm.catalog.size} 只精灵）" else "❌ 暂未读取到目录"}", fontSize = 12.5.sp, color = TextSec)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { vm.refreshEnvironment(forceReloadCatalog = true) }) {
                        Text("🔍 重新自动检测", fontSize = 12.5.sp)
                    }
                    OutlinedButton(onClick = { vm.requestShizuku() }) {
                        Text(if (vm.shizukuInstalled) "⚡ 授权 Shizuku" else "Shizuku（可选）", fontSize = 12.5.sp)
                    }
                }
            }
        }

        // Built-in Wireless Debugging (No Shizuku required!)
        var devEnabled by remember { mutableStateOf(isDeveloperOptionsEnabled(ctx)) }
        var showDevGuide by remember { mutableStateOf(!devEnabled) }
        DisposableEffect(ctx) {
            val owner = ctx as? LifecycleOwner
            val observer = LifecycleEventObserver { _, event ->
                if (event == Lifecycle.Event.ON_RESUME) {
                    val nowEnabled = isDeveloperOptionsEnabled(ctx)
                    if (nowEnabled && !devEnabled) {
                        showDevGuide = false
                    }
                    devEnabled = nowEnabled
                }
            }
            owner?.lifecycle?.addObserver(observer)
            onDispose { owner?.lifecycle?.removeObserver(observer) }
        }

        val startNotifPairingAndOpenDev: () -> Unit = {
            if (!isDeveloperOptionsEnabled(ctx)) {
                openDeviceInfoInNewWindow(ctx)
            } else {
                try {
                    WirelessPairingService.start(ctx)
                } catch (_: Throwable) {
                }
                openDeveloperOptionsInNewWindow(ctx)
            }
        }
        val notifPermLauncher = rememberLauncherForActivityResult(
            ActivityResultContracts.RequestPermission(),
        ) { granted ->
            if (granted) {
                startNotifPairingAndOpenDev()
            } else {
                openDeveloperOptionsInNewWindow(ctx)
            }
        }

        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("免装 Shizuku：内置本机无线调试（推荐）", fontWeight = FontWeight.Bold, fontSize = 15.sp, color = AccentTeal)

                if (!devEnabled) {
                    Surface(
                        color = BgWarnBanner,
                        shape = RoundedCornerShape(10.dp),
                        border = BorderStroke(1.dp, Color(0x66F59E0B)),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(
                                "⚠️ 检测到当前设备尚未开启「开发者模式」",
                                fontWeight = FontWeight.Bold,
                                fontSize = 13.sp,
                                color = Color(0xFFFDE68A),
                            )
                            Text(
                                "系统未开启开发者模式时无法直接跳进「开发者选项」。请先点下方按钮打开「关于本机」，连续快速点击版本号 7 次，看到“已处于开发者模式”后返回本页即可（开启一次永久生效）。",
                                fontSize = 12.sp,
                                color = Color(0xFFE5E7EB),
                                lineHeight = 17.sp,
                            )
                            Button(
                                onClick = { openDeviceInfoInNewWindow(ctx) },
                                colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFD97706)),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Icon(Icons.Default.PhoneAndroid, null, modifier = Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text("先前往「关于本机」连点 7 下版本号开启")
                            }
                        }
                    }
                } else {
                    Text(
                        "✅ 已检测到「开发者模式」已开启",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = Color(0xFF4ADE80),
                    )
                }

                // Collapsible brand-by-brand developer mode & wireless debugging guide
                Surface(
                    color = BgElev,
                    shape = RoundedCornerShape(10.dp),
                    border = BorderStroke(1.dp, BorderBlue),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(Modifier.padding(12.dp)) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable { showDevGuide = !showDevGuide },
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                "📖 常见手机开启开发者模式与无线调试教程",
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 12.5.sp,
                                color = TextPrimary,
                            )
                            Icon(
                                if (showDevGuide) Icons.Default.ExpandLess else Icons.Default.ExpandMore,
                                contentDescription = null,
                                tint = TextSec,
                            )
                        }
                        if (showDevGuide) {
                            Spacer(Modifier.height(8.dp))
                            val guides = listOf(
                                "小米 / 红米（HyperOS / MIUI）" to "设置 → 我的设备 → 全部参数与信息 → 连点「OS / MIUI 版本」7 次；返回 更多设置 → 开发者选项 → 无线调试（建议同开「USB调试(安全设置)」）。",
                                "OPPO / 一加 / 真我（ColorOS）" to "设置 → 关于本机 → 版本信息 → 连点「版本号」7 次；返回 系统与更新 / 其他设置 → 开发者选项 → 无线调试。",
                                "vivo / iQOO（OriginOS）" to "设置 → 系统管理 → 关于手机 → 版本信息 → 连点「软件版本号」7 次；返回 系统管理 → 开发者选项 → 无线调试。",
                                "华为 / 荣耀（HarmonyOS / MagicOS）" to "设置 → 关于手机 → 连点「版本号」7 次；返回 系统和更新 → 开发人员选项 → 无线调试。",
                                "三星（OneUI）" to "设置 → 关于手机 → 软件信息 → 连点「编译编号」7 次；返回设置最底部 开发者选项 → 无线调试。",
                                "原生安卓 / Pixel / 模拟器" to "设置 → 关于手机 / 平板电脑 → 连点「版本号」7 次；返回 系统 → 开发者选项 → 无线调试（MuMu 等模拟器免配对，直接点下方自动连接）。",
                            )
                            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                guides.forEach { (brand, steps) ->
                                    Text(brand, fontWeight = FontWeight.Bold, fontSize = 12.sp, color = Color(0xFF93C5FD))
                                    Text(steps, fontSize = 11.5.sp, color = TextSec, lineHeight = 16.sp)
                                }
                                Text(
                                    "💡 提示：开启「无线调试」需要手机连着 Wi-Fi（纯流量时系统会灰显该开关）。",
                                    fontSize = 11.5.sp,
                                    color = Color(0xFFFDE68A),
                                    lineHeight = 16.sp,
                                )
                            }
                        }
                    }
                }

                Text(
                    "无需分屏：① 点下方蓝色按钮 → ② 开启「无线调试」开关（已配对过的手机通知栏会自动捕获最新端口并秒连；如开关本来开着却没弹出连接，点通知栏「重试连接」或开关一次无线调试，也可直接在通知栏回复主界面 5 位端口号！） → ③ 首次未配对时点「使用配对码配对设备」，下拉通知栏输入 6 位码即可。\n如偏好分屏，也可手动填入下方。",
                    fontSize = 12.sp,
                    color = TextSec,
                    lineHeight = 18.sp,
                )
                Button(
                    onClick = {
                        if (!isDeveloperOptionsEnabled(ctx)) {
                            openDeviceInfoInNewWindow(ctx)
                        } else if (Build.VERSION.SDK_INT >= 33 &&
                            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                        ) {
                            notifPermLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                        } else {
                            startNotifPairingAndOpenDev()
                        }
                    },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.NotificationsActive, null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(if (devEnabled) "免分屏：通知栏配对 / 自动连接" else "先去「关于本机」开启开发者模式")
                }
                OutlinedButton(
                    onClick = { openDeveloperOptionsInNewWindow(ctx) },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.Settings, null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(if (devEnabled) "仅在独立窗口打开「开发者选项」（支持分屏）" else "尝试直接打开「开发者选项」")
                }

                Text(
                    "① 首次配对才填（已配对过直接留空）：",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = TextSec,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = pairPort,
                        onValueChange = { pairPort = it },
                        label = { Text("配对端口") },
                        placeholder = { Text("如 37123") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        modifier = Modifier.weight(1f),
                    )
                    OutlinedTextField(
                        value = pairCode,
                        onValueChange = { pairCode = it },
                        label = { Text("6位配对码") },
                        placeholder = { Text("如 123456") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        modifier = Modifier.weight(1f),
                    )
                }

                Text(
                    "② 已配对直接连接（填无线调试主界面「IP地址和端口」冒号后 5 位）：",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = AccentTeal,
                )
                OutlinedTextField(
                    value = connectPort,
                    onValueChange = { connectPort = it },
                    label = { Text("无线调试连接端口（主界面 5 位端口 / 模拟器 5555）") },
                    placeholder = { Text("留空则配对后自动发现，或填主界面端口") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth(),
                )

                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = { vm.pairWirelessAdb(pairPort, pairCode, connectPort) },
                        enabled = !vm.isBusy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("配对并连接")
                    }
                    FilledTonalButton(
                        onClick = { vm.connectAdbPort(connectPort) },
                        enabled = !vm.isBusy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("直接/自动连接")
                    }
                }
            }
        }
    }
}

@Composable
private fun SmallBadge(text: String, fg: Color, bg: Color) {
    Surface(color = bg, shape = RoundedCornerShape(6.dp)) {
        Text(
            text = text,
            color = fg,
            fontSize = 10.5.sp,
            fontWeight = FontWeight.SemiBold,
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
        )
    }
}

private fun isDeveloperOptionsEnabled(ctx: Context): Boolean {
    return try {
        Settings.Global.getInt(
            ctx.contentResolver,
            Settings.Global.DEVELOPMENT_SETTINGS_ENABLED,
            0,
        ) == 1
    } catch (_: Throwable) {
        false
    }
}

private fun openDeviceInfoInNewWindow(ctx: Context) {
    // Use NEW_TASK | MULTIPLE_TASK ONLY — never FLAG_ACTIVITY_LAUNCH_ADJACENT, which makes
    // OriginOS/ColorOS try to force split-screen and toast "该应用不支持分屏".
    val flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_MULTIPLE_TASK
    val infoIntent = Intent(Settings.ACTION_DEVICE_INFO_SETTINGS).addFlags(flags)
    try {
        ctx.applicationContext.startActivity(infoIntent)
    } catch (_: Throwable) {
        val fallback = Intent(Settings.ACTION_SETTINGS).addFlags(flags)
        ctx.applicationContext.startActivity(fallback)
    }
}

private fun openDeveloperOptionsInNewWindow(ctx: Context) {
    // Launch System Settings in a separate Recents task window without forcing adjacent split-screen.
    if (!isDeveloperOptionsEnabled(ctx)) {
        openDeviceInfoInNewWindow(ctx)
        return
    }
    val flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_MULTIPLE_TASK
    val devIntent = Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS).addFlags(flags)
    try {
        ctx.applicationContext.startActivity(devIntent)
    } catch (_: Throwable) {
        val fallback = Intent(Settings.ACTION_SETTINGS).addFlags(flags)
        ctx.applicationContext.startActivity(fallback)
    }
}


@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SwfWorkshopSubTab(vm: StudioViewModel) {
    val ctx = LocalContext.current
    var officialPidInput by remember { mutableStateOf("") }
    var officialIsSkin by remember { mutableStateOf(false) }

    val inspect = vm.currentSwfInspect
    var outputName by remember(inspect?.filename, vm.swfSourcePid) {
        mutableStateOf(
            when {
                vm.swfSourceMode == "official" && vm.swfSourcePid.isNotEmpty() -> "official_${vm.swfSourcePid}"
                else -> inspect?.defaultName ?: "swf_custom"
            }
        )
    }
    var alignPid by remember(inspect?.filename, vm.swfSourcePid, vm.swfSourceMode) {
        mutableStateOf(if (vm.swfSourceMode == "official") vm.swfSourcePid else "")
    }
    var zoomVal by remember(inspect?.filename, vm.swfPreferredZoom) {
        mutableStateOf(vm.swfPreferredZoom.coerceIn(0.75f, 2.5f))
    }
    var maxAtlas by remember(inspect?.filename, vm.swfPreferredZoom) {
        mutableIntStateOf(
            if (vm.swfPreferredZoom >= 1.95f) 8192
            else com.minakami.seerskin.core.SwfBundleCompiler.defaultRecommendedMaxAtlas()
        )
    }
    var widescreenCurtain by remember { mutableStateOf(true) }
    var exportHead by remember { mutableStateOf(true) }

    val seqEnabled = remember(inspect?.filename) {
        mutableStateMapOf<String, Boolean>().apply {
            inspect?.sequences?.forEach { put(it.name, true) }
        }
    }
    val hitInputs = remember(inspect?.filename) {
        mutableStateMapOf<String, String>().apply {
            inspect?.sequences?.forEach { put(it.name, it.hitFrames.joinToString(",")) }
        }
    }

    var previewBundleItem by remember { mutableStateOf<com.minakami.seerskin.core.SwfBundleCompiler.CompiledBundleItem?>(null) }
    var installDialogItem by remember { mutableStateOf<com.minakami.seerskin.core.SwfBundleCompiler.CompiledBundleItem?>(null) }

    val swfPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            val name = resolveUriDisplayName(ctx, uri)
            vm.importLocalSwfUri(uri, name)
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("1. Flash .swf 来源（纯手机端 Skia 矢量编译）", fontWeight = FontWeight.Bold, fontSize = 15.sp, color = TextPrimary)
                    Text(
                        "支持直连淘米官服 F 端复活绝版空壳/8K高清重制老精灵，也支持从「🎭 玩家自制」下载或导入手机本地 .swf 文件（自动识别 AS3 命中帧与纯色宽屏延展）。",
                        fontSize = 12.sp,
                        color = TextSec,
                        lineHeight = 17.sp,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        PetPickerField(
                            value = officialPidInput,
                            onValueChange = { officialPidInput = it },
                            label = "官服精灵/皮肤序号",
                            placeholder = "如 5357 / 15003",
                            vm = vm,
                            multiSelect = false,
                            pickerTitle = "搜索要从官服 F 端拉取的精灵",
                            defaultFilter = "special",
                            modifier = Modifier.weight(1f),
                        )
                        Button(
                            onClick = { vm.fetchOfficialSwfAndLoad(officialPidInput, isSkin = officialIsSkin, preset8k = true) },
                            enabled = !vm.isBusy && officialPidInput.isNotBlank(),
                            modifier = Modifier.padding(top = 8.dp),
                        ) { Text("官服拉取", fontSize = 12.5.sp) }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.clickable { officialIsSkin = !officialIsSkin },
                        ) {
                            Checkbox(checked = officialIsSkin, onCheckedChange = { officialIsSkin = it })
                            Text("皮肤（<100万自动 +140万）", fontSize = 12.sp, color = TextSec)
                        }
                        FilledTonalButton(
                            onClick = { swfPicker.launch(arrayOf("*/*")) },
                            enabled = !vm.isBusy,
                        ) {
                            Icon(Icons.Default.FolderOpen, null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("选择本地 .swf", fontSize = 12.sp)
                        }
                    }
                }
            }
        }

        if (inspect != null) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.7f)),
                    shape = RoundedCornerShape(14.dp),
                ) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text("2. 体检与参数配置：${inspect.filename}", fontWeight = FontWeight.Bold, fontSize = 15.sp, color = TextPrimary)
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            SmallBadge("${inspect.sig} v${inspect.version} · ${inspect.fps.toInt()} FPS", Color(0xFF93C5FD), Color(0x223B82F6))
                            SmallBadge("${inspect.sequences.size} 动作 / ${inspect.totalFrames} 帧", AccentTeal, Color(0x2214B8A6))
                            SmallBadge("矢量件 ${inspect.shapeCount}", Color(0xFF4ADE80), Color(0x224ADE80))
                            if (inspect.morphCount > 0) SmallBadge("变形 ${inspect.morphCount}", Color(0xFFA78BFA), Color(0x268B5CF6))
                            if (inspect.bitmapCount > 0) SmallBadge("位图 ${inspect.bitmapCount}", AccentAmber, Color(0x22F59E0B))
                            if (inspect.filterCount > 0) SmallBadge("滤镜 ${inspect.filterCount}", Color(0xFF38BDF8), Color(0x2238BDF8))
                        }

                        if (inspect.isBitmapHeavy && vm.swfSourceMode == "official") {
                            Surface(
                                color = BgWarnBanner,
                                shape = RoundedCornerShape(8.dp),
                                border = BorderStroke(1.dp, Color(0x66F59E0B)),
                            ) {
                                Text(
                                    "⚠️ ${inspect.remasterHint}",
                                    fontSize = 11.5.sp,
                                    color = TextWarnBanner,
                                    modifier = Modifier.padding(10.dp),
                                    lineHeight = 16.sp,
                                )
                            }
                        } else {
                            Text(inspect.remasterHint, fontSize = 12.sp, color = TextSec, lineHeight = 17.sp)
                        }

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                            OutlinedButton(
                                onClick = {
                                    zoomVal = 1.5f
                                    maxAtlas = com.minakami.seerskin.core.SwfBundleCompiler.defaultRecommendedMaxAtlas()
                                },
                                modifier = Modifier.weight(1f),
                            ) { Text("⚡ 标准超清 (1.5x · 自动8K)", fontSize = 11.5.sp, maxLines = 1) }
                            FilledTonalButton(
                                onClick = { zoomVal = 2.0f; maxAtlas = 8192 },
                                modifier = Modifier.weight(1f),
                            ) { Text("💎 8K 重制 (2.0x · 8K)", fontSize = 11.5.sp, maxLines = 1) }
                        }

                        OutlinedTextField(
                            value = outputName,
                            onValueChange = { outputName = it },
                            label = { Text("输出成品名") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        PetPickerField(
                            value = alignPid,
                            onValueChange = { alignPid = it },
                            label = "对齐站位基准精灵（可留空）",
                            placeholder = "搜名称或输序号，如 5357 / 3788",
                            vm = vm,
                            multiSelect = false,
                            pickerTitle = "选择用于站位对齐的官方精灵",
                            defaultFilter = "cached",
                        )

                        Text("清晰度倍率：${"%.2f".format(zoomVal)}x   |   图集上限：${maxAtlas}px ASTC_5x5", fontSize = 12.sp, color = TextPrimary)
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf(1.0f, 1.5f, 2.0f, 2.5f).forEach { z ->
                                FilterChip(
                                    selected = kotlin.math.abs(zoomVal - z) < 0.05f,
                                    onClick = { zoomVal = z },
                                    label = { Text("${z}x", fontSize = 11.5.sp) },
                                )
                            }
                            FilterChip(
                                selected = maxAtlas == 4096,
                                onClick = { maxAtlas = 4096 },
                                label = { Text("4K", fontSize = 11.5.sp) },
                            )
                            FilterChip(
                                selected = maxAtlas == 8192,
                                onClick = { maxAtlas = 8192 },
                                label = { Text("8K", fontSize = 11.5.sp) },
                            )
                        }

                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.clickable { widescreenCurtain = !widescreenCurtain },
                        ) {
                            Checkbox(checked = widescreenCurtain, onCheckedChange = { widescreenCurtain = it })
                            Text("宽屏全屏幕布延展（修复雷雨夜黑幕露边）", fontSize = 12.sp, color = TextPrimary)
                        }
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.clickable { exportHead = !exportHead },
                        ) {
                            Checkbox(checked = exportHead, onCheckedChange = { exportHead = it })
                            Text("自动生成 200×200 专属头像", fontSize = 12.sp, color = TextPrimary)
                        }

                        HorizontalDivider(color = BorderBlue)
                        Text("动作序列与命中帧（已自动解析 DoABC 脚本）：", fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = TextSec)
                        inspect.sequences.forEach { seq ->
                            val checked = seqEnabled[seq.name] ?: true
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Checkbox(
                                    checked = checked,
                                    onCheckedChange = { v ->
                                        if (seq.name != "standby") seqEnabled[seq.name] = v
                                    },
                                    enabled = seq.name != "standby",
                                )
                                Text(
                                    "${seq.label}(${seq.frameCount}f)",
                                    fontSize = 12.sp,
                                    color = TextPrimary,
                                    modifier = Modifier.width(86.dp),
                                )
                                if (seq.name != "standby") {
                                    OutlinedTextField(
                                        value = hitInputs[seq.name] ?: "",
                                        onValueChange = { hitInputs[seq.name] = it },
                                        placeholder = { Text("命中帧") },
                                        singleLine = true,
                                        modifier = Modifier.weight(1f),
                                    )
                                } else {
                                    Text("锚点基准（必选）", fontSize = 11.5.sp, color = TextSec)
                                }
                            }
                        }

                        Button(
                            onClick = {
                                val chosenSeqs = inspect.sequences
                                    .filter { seqEnabled[it.name] != false }
                                    .map { it.name }
                                val hitsMap = HashMap<String, List<Int>>()
                                inspect.sequences.forEach { s ->
                                    val txt = hitInputs[s.name].orEmpty()
                                    val parsed = txt.split(",", "，", " ")
                                        .mapNotNull { it.trim().toIntOrNull() }
                                        .filter { it >= 0 }
                                    hitsMap[s.name] = parsed
                                }
                                vm.compileCurrentSwf(
                                    com.minakami.seerskin.core.SwfBundleCompiler.CompileOptions(
                                        outputName = outputName.trim(),
                                        zoom = zoomVal,
                                        maxAtlas = maxAtlas,
                                        selectedSeqs = chosenSeqs,
                                        hitOverrides = hitsMap,
                                        widescreenCurtain = widescreenCurtain,
                                        alignOfficialPid = alignPid.trim(),
                                        sourcePid = vm.swfSourcePid.ifEmpty { alignPid.trim() },
                                        sourceCommunityId = vm.swfSourceCommunityId,
                                        exportHead = exportHead,
                                    )
                                )
                            },
                            enabled = vm.gameValid && !vm.isBusy,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(Icons.Default.Bolt, null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text(
                                if (vm.gameValid) "⚡ 开始原生矢量编译 (${maxAtlas}px ASTC_5x5)" else "请先在「权限设置」完成授权",
                                fontSize = 13.sp,
                            )
                        }
                    }
                }
            }
        }

        item {
            Text(
                "3. 已转换成品模型库（共 ${vm.compiledSwfBundles.size} 个）",
                fontWeight = FontWeight.Bold,
                fontSize = 15.sp,
                color = TextPrimary,
            )
        }

        if (vm.compiledSwfBundles.isEmpty()) {
            item {
                Text(
                    "暂无本地编译成品，在上方拉取官服 SWF 或从「🎭 玩家自制」下载转化即可生成。",
                    fontSize = 12.5.sp,
                    color = TextSec,
                )
            }
        } else {
            items(vm.compiledSwfBundles, key = { it.bundleFilename }) { cb ->
                val headBmp = remember(cb.headPath) {
                    if (cb.headPath.isNotEmpty() && java.io.File(cb.headPath).isFile) {
                        try { BitmapFactory.decodeFile(cb.headPath) } catch (_: Throwable) { null }
                    } else null
                }
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Box(
                                modifier = Modifier
                                    .size(46.dp)
                                    .clip(RoundedCornerShape(10.dp))
                                    .background(Color(0xFF141C2B))
                                    .border(1.dp, BorderBlue, RoundedCornerShape(10.dp)),
                                contentAlignment = Alignment.Center,
                            ) {
                                if (headBmp != null) {
                                    Image(
                                        bitmap = headBmp.asImageBitmap(),
                                        contentDescription = cb.name,
                                        contentScale = ContentScale.Crop,
                                        modifier = Modifier.fillMaxSize(),
                                    )
                                } else {
                                    Text("SWF", fontSize = 10.sp, color = TextSec)
                                }
                            }
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                Text(cb.name, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = TextPrimary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text(
                                    "${cb.sizeBytes / 1024} KB · ${cb.atlasSize}px (scale=${"%.2f".format(cb.packScale)}) · ${cb.tileCount} 贴片 · ${cb.elapsedSec}s",
                                    fontSize = 11.5.sp,
                                    color = TextSec,
                                )
                                if (cb.sequenceLabels.isNotEmpty()) {
                                    Text(cb.sequenceLabels.joinToString(" · "), fontSize = 11.sp, color = AccentTeal, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                            }
                        }
                        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(
                                onClick = { previewBundleItem = cb },
                                modifier = Modifier.weight(1f),
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text("🎬 试看", fontSize = 12.sp) }
                            Button(
                                onClick = { installDialogItem = cb },
                                enabled = vm.gameValid && !vm.isBusy,
                                modifier = Modifier.weight(1.2f),
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text("🧩 装入精灵", fontSize = 12.sp) }
                            OutlinedButton(
                                onClick = { vm.deleteCompiledSwfBundle(cb.bundleFilename) },
                                enabled = !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) { Icon(Icons.Default.Delete, null, tint = AccentDanger, modifier = Modifier.size(16.dp)) }
                        }
                    }
                }
            }
        }
    }

    val activePreview = previewBundleItem
    if (activePreview != null) {
        LocalBundleAnimationPreviewDialog(
            bundleFile = java.io.File(activePreview.bundlePath),
            title = activePreview.name,
            vm = vm,
            onInstallClick = { installDialogItem = activePreview },
            onDismiss = { previewBundleItem = null },
        )
    }

    val activeInstall = installDialogItem
    if (activeInstall != null) {
        InstallCompiledBundleDialog(
            item = activeInstall,
            vm = vm,
            onDismiss = { installDialogItem = null },
        )
    }
}

@Composable
private fun InstallCompiledBundleDialog(
    item: com.minakami.seerskin.core.SwfBundleCompiler.CompiledBundleItem,
    vm: StudioViewModel,
    onDismiss: () -> Unit,
) {
    var targetPid by remember(item.bundleFilename) { mutableStateOf(item.sourcePid) }
    var syncHead by remember { mutableStateOf(item.headPath.isNotEmpty()) }
    var showHeadCrop by remember { mutableStateOf(false) }
    var customHeadBmp by remember(item.bundleFilename) { mutableStateOf<Bitmap?>(null) }

    DisposableEffect(Unit) {
        onDispose {
            customHeadBmp?.let { if (!it.isRecycled) it.recycle() }
        }
    }

    val targetIds = remember(targetPid) {
        targetPid.trim()
            .split(Regex("[\\s,，;；/]+"))
            .map { it.removePrefix("#").trim() }
            .filter { it.isNotEmpty() && it.all(Char::isDigit) }
            .distinct()
    }
    val targetCount = targetIds.size

    Dialog(onDismissRequest = onDismiss) {
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, AccentTeal),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("🧩 将成品装入游戏精灵", fontWeight = FontWeight.ExtraBold, fontSize = 15.5.sp, color = TextPrimary)
                Text("成品：${item.name}（${item.atlasSize}px · ASTC_5x5）", fontSize = 12.sp, color = TextSec)
                PetPickerField(
                    value = targetPid,
                    onValueChange = { targetPid = it },
                    label = "目标精灵/皮肤（支持搜索与多选批量）",
                    placeholder = "点右侧「选多只」搜中文名，如 3788",
                    vm = vm,
                    multiSelect = true,
                    pickerTitle = "选择要装入的目标精灵（可多选）",
                    defaultFilter = "cached",
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.clickable { syncHead = !syncHead },
                    ) {
                        Checkbox(checked = syncHead, onCheckedChange = { syncHead = it })
                        Text("同步写入 200×200 头像", fontSize = 12.5.sp, color = TextPrimary)
                    }
                    if (syncHead) {
                        TextButton(
                            onClick = { showHeadCrop = true },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                        ) {
                            Text(
                                if (customHeadBmp != null) "✂️ 已微调·重调" else "✂️ 微调头像",
                                fontSize = 11.5.sp,
                                color = AccentTeal,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                    }
                }
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = onDismiss, modifier = Modifier.weight(1f)) { Text("取消") }
                    Button(
                        onClick = {
                            val headToPass = if (syncHead) customHeadBmp else null
                            vm.installCompiledSwfToPet(item, targetPid, syncHead, customHeadBitmap = headToPass)
                            onDismiss()
                        },
                        enabled = targetCount > 0 && !vm.isBusy,
                        modifier = Modifier.weight(1.3f),
                    ) { Text(if (targetCount > 1) "批量装入 ($targetCount 只)" else "确认装入游戏") }
                }
            }
        }
    }

    if (showHeadCrop) {
        AvatarCropDialog(
            title = "✂️ 微调成品头像 · ${item.name}",
            targetPid = targetIds.firstOrNull() ?: item.sourcePid,
            skinPidHint = item.sourcePid,
            localBundlePath = item.bundlePath,
            vm = vm,
            confirmLabel = "✅ 使用此微调头像",
            onConfirm = { cropped ->
                customHeadBmp?.let { if (!it.isRecycled) it.recycle() }
                customHeadBmp = cropped
                syncHead = true
                showHeadCrop = false
            },
            onDismiss = { showHeadCrop = false },
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CommunitySwfSubTab(vm: StudioViewModel) {
    val snap = vm.communitySnapshot
    var searchQuery by remember { mutableStateOf("") }
    var activeCat by remember { mutableStateOf("all") }
    val selectedFormIdxMap = remember { mutableStateMapOf<String, Int>() }
    var previewBundleItem by remember { mutableStateOf<com.minakami.seerskin.core.SwfBundleCompiler.CompiledBundleItem?>(null) }
    var installDialogItem by remember { mutableStateOf<com.minakami.seerskin.core.SwfBundleCompiler.CompiledBundleItem?>(null) }

    LaunchedEffect(Unit) {
        if (vm.communitySnapshot == null) {
            vm.refreshCommunitySwf(remote = false)
        }
    }

    val cards = remember(snap, activeCat, searchQuery) {
        if (snap == null) emptyList()
        else com.minakami.seerskin.core.CommunitySwfRepository.buildDisplayCards(snap.items, activeCat, searchQuery)
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            val ctxSwf = LocalContext.current
            var showSubmitGuide by remember { mutableStateOf(false) }
            if (showSubmitGuide) {
                var subTitle by remember { mutableStateOf("") }
                var subAuthor by remember { mutableStateOf("") }
                var subTarget by remember { mutableStateOf("") }
                var subNote by remember { mutableStateOf("") }
                var pickedSwfName by remember { mutableStateOf("") }
                var pickedSwfInfo by remember { mutableStateOf("") }
                var pickedSwfOk by remember { mutableStateOf(false) }

                val swfCheckPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
                    if (uri != null) {
                        try {
                            var fname = "custom.swf"
                            ctxSwf.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                                if (c.moveToFirst()) fname = c.getString(0) ?: fname
                            }
                            val md = java.security.MessageDigest.getInstance("SHA-256")
                            var totalBytes = 0L
                            val hdr = ByteArray(3)
                            var hdrRead = 0
                            ctxSwf.contentResolver.openInputStream(uri)?.use { ins ->
                                val buf = ByteArray(16384)
                                while (true) {
                                    val n = ins.read(buf)
                                    if (n <= 0) break
                                    if (hdrRead < 3) {
                                        val take = minOf(3 - hdrRead, n)
                                        System.arraycopy(buf, 0, hdr, hdrRead, take)
                                        hdrRead += take
                                    }
                                    md.update(buf, 0, n)
                                    totalBytes += n
                                }
                            }
                            val sig = String(hdr, 0, hdrRead, Charsets.US_ASCII)
                            val validSwf = sig == "FWS" || sig == "CWS" || sig == "ZWS"
                            val sha = md.digest().joinToString("") { "%02x".format(it) }
                            val mb = "%.2f MB".format(totalBytes / (1024.0 * 1024.0))
                            pickedSwfName = fname
                            pickedSwfOk = validSwf
                            pickedSwfInfo = if (validSwf) {
                                "✅ 合法 SWF ($sig) · $mb · SHA-256: ${sha.take(16)}..."
                            } else {
                                "⚠️ 文件头不是标准 SWF ($sig)，请确认选择了真正的 .swf 动画文件"
                            }
                            if (subTitle.isBlank()) {
                                subTitle = fname.removeSuffix(".swf").removeSuffix(".SWF")
                            }
                        } catch (t: Throwable) {
                            pickedSwfOk = false
                            pickedSwfInfo = "读取文件失败：${t.message}"
                        }
                    }
                }

                fun buildSubmissionText(): String {
                    val t = subTitle.trim().ifEmpty { "（请填写皮肤名称）" }
                    val a = subAuthor.trim().ifEmpty { "（请填写作者署名）" }
                    val tg = subTarget.trim().ifEmpty { "（请填写适配精灵序号/名称）" }
                    val nt = subNote.trim().ifEmpty { "无" }
                    val fLine = if (pickedSwfName.isNotEmpty()) "\n- 文件信息：$pickedSwfName（$pickedSwfInfo）" else ""
                    return "【自制 SWF 展厅投稿】\n" +
                        "- 皮肤名称：$t\n" +
                        "- 作者署名：$a\n" +
                        "- 适配精灵：$tg\n" +
                        "- 补充说明：$nt$fLine\n" +
                        "（请将 .swf 文件一并发送或拖入附件）"
                }

                val screenHSwf = LocalConfiguration.current.screenHeightDp
                Dialog(
                    onDismissRequest = { showSubmitGuide = false },
                    properties = DialogProperties(usePlatformDefaultWidth = false),
                ) {
                    Card(
                        modifier = Modifier
                            .widthIn(max = 520.dp)
                            .fillMaxWidth(0.92f)
                            .heightIn(max = (screenHSwf * 0.84f).coerceIn(380f, 680f).dp),
                        shape = RoundedCornerShape(16.dp),
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(1.dp, BorderBlue),
                    ) {
                        Column(Modifier.fillMaxWidth()) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .background(BgElev)
                                    .padding(horizontal = 14.dp, vertical = 10.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    "📮 投稿自制 SWF 上架云端展厅",
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 15.sp,
                                    color = TextPrimary,
                                )
                                IconButton(
                                    onClick = { showSubmitGuide = false },
                                    modifier = Modifier.size(30.dp),
                                ) {
                                    Icon(Icons.Default.Close, contentDescription = "关闭", tint = TextSec)
                                }
                            }
                            HorizontalDivider(color = BorderBlue)

                            Column(
                                modifier = Modifier
                                    .weight(1f, fill = false)
                                    .verticalScroll(rememberScrollState())
                                    .padding(14.dp),
                                verticalArrangement = Arrangement.spacedBy(9.dp),
                            ) {
                                Text(
                                    "填好下方作品信息（可选本地 .swf 预检），即可一键跳到预填好的 GitHub 投稿页，或一键复制投稿卡片去水友群发送，审核通过后约 15 秒同步上架双端展厅并署名致谢！",
                                    fontSize = 12.sp,
                                    color = TextSec,
                                    lineHeight = 17.sp,
                                )
                                OutlinedTextField(
                                    value = subTitle,
                                    onValueChange = { subTitle = it },
                                    label = { Text("皮肤名称（如：萌君索伦森）", fontSize = 12.sp) },
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    OutlinedTextField(
                                        value = subAuthor,
                                        onValueChange = { subAuthor = it },
                                        label = { Text("作者署名", fontSize = 12.sp) },
                                        singleLine = true,
                                        modifier = Modifier.weight(1f),
                                    )
                                    OutlinedTextField(
                                        value = subTarget,
                                        onValueChange = { subTarget = it },
                                        label = { Text("适配精灵/序号", fontSize = 12.sp) },
                                        singleLine = true,
                                        modifier = Modifier.weight(1f),
                                    )
                                }
                                OutlinedTextField(
                                    value = subNote,
                                    onValueChange = { subNote = it },
                                    label = { Text("补充说明（选填，如双形态/灵感来源）", fontSize = 12.sp) },
                                    singleLine = true,
                                    modifier = Modifier.fillMaxWidth(),
                                )
                                OutlinedButton(
                                    onClick = { swfCheckPicker.launch(arrayOf("*/*")) },
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Text(
                                        if (pickedSwfName.isEmpty()) "📂 选本地 .swf 预检合法性与 SHA-256（可选）" else "📂 重新选择 .swf（已选：$pickedSwfName）",
                                        fontSize = 12.sp,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                                if (pickedSwfInfo.isNotEmpty()) {
                                    Text(
                                        pickedSwfInfo,
                                        fontSize = 11.5.sp,
                                        color = if (pickedSwfOk) AccentEmerald else AccentAmber,
                                        lineHeight = 16.sp,
                                    )
                                }
                                Surface(
                                    color = BgElev,
                                    shape = RoundedCornerShape(10.dp),
                                    border = BorderStroke(1.dp, BorderBlue),
                                    modifier = Modifier.fillMaxWidth(),
                                ) {
                                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                        Text("两种投稿方式（任选其一）：", fontWeight = FontWeight.Bold, fontSize = 12.sp, color = TextPrimary)
                                        Text("• 渠道一（国内最快免梯）：点下方复制投稿信息 & 群号 815984663，进群发 .swf 文件给群主即可。", fontSize = 11.5.sp, color = AccentBlue, lineHeight = 16.sp)
                                        Text("• 渠道二（GitHub 直达）：点下方「🌐 前往 GitHub 投稿」自动打开预填好的 Issue 页面，附上网盘/直链或直接拖入文件提交。", fontSize = 11.5.sp, color = TextSec, lineHeight = 16.sp)
                                        Text("💡 只想自己先体验？直接切到旁边「⚡ SWF 转换」即可本地离线导入游戏！", fontSize = 11.sp, color = AccentTeal, lineHeight = 15.sp)
                                    }
                                }
                            }

                            HorizontalDivider(color = BorderBlue)
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .background(BgElev)
                                    .padding(12.dp),
                                verticalArrangement = Arrangement.spacedBy(7.dp),
                            ) {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    Button(
                                        onClick = {
                                            val clipTxt = buildSubmissionText() + "\n水友投稿 QQ 群：815984663"
                                            try {
                                                val cm = ctxSwf.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                                                cm?.setPrimaryClip(ClipData.newPlainText("SeerSkinSwfSubmit", clipTxt))
                                                vm.showSnack("已复制投稿信息与 QQ 群号 815984663，可直接去群里粘贴发文件！")
                                            } catch (_: Throwable) {
                                                vm.showSnack("投稿 QQ 群号：815984663")
                                            }
                                        },
                                        modifier = Modifier.weight(1f),
                                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 8.dp),
                                    ) { Text("📋 复制信息 & 群号", fontSize = 12.sp, maxLines = 1) }

                                    FilledTonalButton(
                                        onClick = {
                                            val issueTitle = "[SWF投稿] ${subTitle.trim().ifEmpty { "自制皮肤名称" }}（作者：${subAuthor.trim().ifEmpty { "署名" }}）"
                                            val issueBody = buildSubmissionText() + "\n\n> 提示：GitHub Issue 附件不支持直接上传 .swf 后缀时，可先压缩为 `.zip` 再拖入评论框，或附上分享链接。"
                                            val url = "https://github.com/MinakamiYuqi/SeerSkin-Studio/issues/new" +
                                                "?title=${Uri.encode(issueTitle)}&body=${Uri.encode(issueBody)}"
                                            try {
                                                ctxSwf.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                                                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                                })
                                            } catch (t: Throwable) {
                                                vm.showSnack("无法打开浏览器：${t.message}")
                                            }
                                        },
                                        modifier = Modifier.weight(1f),
                                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 8.dp),
                                    ) { Text("🌐 前往 GitHub 投稿", fontSize = 12.sp, maxLines = 1) }
                                }
                            }
                        }
                    }
                }
            }
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            "🎭 玩家自制 SWF 云端展厅（${snap?.items?.size ?: 0} 款）",
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.5.sp,
                            color = TextPrimary,
                            modifier = Modifier.weight(1f),
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            OutlinedButton(
                                onClick = { showSubmitGuide = true },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text("📮 投稿", fontSize = 11.5.sp) }
                            OutlinedButton(
                                onClick = { vm.refreshCommunitySwf(remote = true) },
                                enabled = !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text("🔄 同步", fontSize = 11.5.sp) }
                        }
                    }
                    Text(
                        "仅内置轻量预览图，原始 SWF 按需从 GitHub/CDN 镜像下载并校验 SHA-256，支持双形态卡内切换、手机端原生矢量编译与多目标批量装入。",
                        fontSize = 12.sp,
                        color = TextSec,
                        lineHeight = 17.sp,
                    )
                    OutlinedTextField(
                        value = searchQuery,
                        onValueChange = { searchQuery = it },
                        label = { Text("搜索皮肤 / 小米饭 / 索子黄金葱 / 天尊 / 序号") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (snap != null) {
                        val allTabs = buildList {
                            add(com.minakami.seerskin.core.CommunitySwfRepository.CategoryTab("all", "全部"))
                            snap.categories.forEach { c ->
                                if (c.id != "all" && c.id != "downloaded") add(c)
                            }
                            add(com.minakami.seerskin.core.CommunitySwfRepository.CategoryTab("downloaded", "已下载"))
                        }
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            items(allTabs) { cat ->
                                val cnt = snap.counts[cat.id] ?: 0
                                FilterChip(
                                    selected = activeCat == cat.id,
                                    onClick = { activeCat = cat.id },
                                    label = { Text("${cat.label}($cnt)", fontSize = 11.5.sp) },
                                )
                            }
                        }
                    }
                }
            }
        }

        items(cards, key = { it.key }) { card ->
            val activeIdx = (selectedFormIdxMap[card.key] ?: 0).coerceIn(0, card.forms.lastIndex)
            val f = card.forms[activeIdx]
            val previewBmp = rememberCommunityPreviewBitmap(
                itemId = f.id,
                repo = snap?.repo ?: com.minakami.seerskin.core.CommunitySwfRepository.DEFAULT_REPO,
                branch = snap?.branch ?: com.minakami.seerskin.core.CommunitySwfRepository.DEFAULT_BRANCH,
            )
            val mbText = "%.1f MB".format(f.sizeBytes / (1024.0 * 1024.0))

            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (f.compiledBundle.isNotEmpty()) AccentTeal else BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(175.dp)
                            .clipToBounds()
                            .background(Color(0xFF0E1626)),
                    ) {
                        if (previewBmp != null) {
                            Image(
                                bitmap = previewBmp.asImageBitmap(),
                                contentDescription = f.title,
                                contentScale = ContentScale.Crop,
                                modifier = Modifier.fillMaxSize(),
                            )
                        }
                        Surface(
                            color = Color(0xCC0B111E),
                            shape = RoundedCornerShape(99.dp),
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(10.dp),
                        ) {
                            val badgeTxt = when {
                                f.compiledBundle.isNotEmpty() -> "✅ 已转换成品"
                                f.downloaded -> "📦 已缓存 · $mbText"
                                else -> "☁️ $mbText"
                            }
                            Text(
                                badgeTxt,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                color = if (f.compiledBundle.isNotEmpty()) Color(0xFF4ADE80) else Color.White,
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                            )
                        }
                    }

                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(card.title, fontWeight = FontWeight.ExtraBold, fontSize = 15.5.sp, color = TextPrimary)

                        if (card.isGroup && card.forms.size > 1) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                card.forms.forEachIndexed { idx, formItem ->
                                    FilterChip(
                                        selected = idx == activeIdx,
                                        onClick = { selectedFormIdxMap[card.key] = idx },
                                        label = {
                                            Text(
                                                "${formItem.formLabel.ifEmpty { "形态${idx + 1}" }} #${formItem.targetPid}",
                                                fontSize = 11.sp,
                                            )
                                        },
                                    )
                                }
                            }
                        }

                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            if (f.targetPid.isNotEmpty()) {
                                SmallBadge(
                                    "🎭 玩家自制 · 适配 #${f.targetPid} ${f.targetName}",
                                    AccentAmber,
                                    Color(0x22F59E0B),
                                )
                            }
                            if (f.author.isNotEmpty()) {
                                SmallBadge("🎬 ${f.author}", Color(0xFFC4B5FD), Color(0x2A8B5CF6))
                            }
                            if (f.hasTransform) {
                                SmallBadge("含变形", AccentTeal, Color(0x2214B8A6))
                            }
                            SmallBadge("${f.actionCount}动作 / ${f.frameCount}帧", TextSec, Color(0x1F94A3B8))
                        }

                        if (f.summary.isNotEmpty()) {
                            val isLongSummary = f.summary.length > 52
                            var summaryExpanded by remember(f.id) { mutableStateOf(false) }
                            Column(
                                modifier = if (isLongSummary) {
                                    Modifier.clickable { summaryExpanded = !summaryExpanded }
                                } else {
                                    Modifier
                                },
                                verticalArrangement = Arrangement.spacedBy(2.dp),
                            ) {
                                Text(
                                    text = f.summary,
                                    fontSize = 12.sp,
                                    color = TextSec,
                                    lineHeight = 17.sp,
                                    maxLines = if (isLongSummary && !summaryExpanded) 2 else Int.MAX_VALUE,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                if (isLongSummary) {
                                    Text(
                                        text = if (summaryExpanded) "收起简介 ▴" else "展开完整设定 ▾",
                                        fontSize = 11.5.sp,
                                        fontWeight = FontWeight.Medium,
                                        color = AccentTeal,
                                    )
                                }
                            }
                        }

                        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            if (f.compiledBundle.isNotEmpty()) {
                                val cb = vm.compiledSwfBundles.firstOrNull { it.bundleFilename == f.compiledBundle }
                                OutlinedButton(
                                    onClick = { if (cb != null) previewBundleItem = cb },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                    modifier = Modifier.weight(0.9f),
                                ) { Text("🎬 试看", fontSize = 12.sp, maxLines = 1) }
                                OutlinedButton(
                                    onClick = { if (cb != null) installDialogItem = cb },
                                    enabled = vm.gameValid && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                    modifier = Modifier.weight(1.05f),
                                ) { Text("🧩 选目标", fontSize = 12.sp, maxLines = 1) }
                                Button(
                                    onClick = {
                                        if (cb != null && f.targetPid.isNotEmpty()) {
                                            vm.installCompiledSwfToPet(cb, f.targetPid, syncHead = true)
                                        } else if (cb != null) {
                                            installDialogItem = cb
                                        }
                                    },
                                    enabled = vm.gameValid && !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                    modifier = Modifier.weight(1.25f),
                                ) { Text("⚡ 装入 #${f.targetPid.ifEmpty { "精灵" }}", fontSize = 11.5.sp, maxLines = 1) }
                            } else if (f.downloaded) {
                                Button(
                                    onClick = { vm.loadCommunityItemIntoWorkshop(f) },
                                    enabled = !vm.isBusy,
                                    modifier = Modifier.weight(1f),
                                ) { Text("⚡ 送入 SWF 转换工坊", fontSize = 12.5.sp) }
                                OutlinedButton(
                                    onClick = { vm.deleteCommunitySwfCache(f.id, f.title) },
                                    enabled = !vm.isBusy,
                                ) { Icon(Icons.Default.Delete, null, tint = AccentDanger, modifier = Modifier.size(16.dp)) }
                            } else {
                                val dlNow = vm.swfDownloadProgress
                                val isThisDl = dlNow != null && dlNow.itemId == f.id
                                if (isThisDl && dlNow != null) {
                                    val pct = if (dlNow.totalBytes > 0L) {
                                        ((dlNow.downloadedBytes * 100L) / dlNow.totalBytes).toInt().coerceIn(0, 100)
                                    } else -1
                                    if (dlNow.paused) {
                                        Button(
                                            onClick = { vm.resumeCommunitySwfDownload() },
                                            modifier = Modifier.weight(1f),
                                        ) { Text("▶ 继续下载${if (pct >= 0) " ($pct%)" else ""}", fontSize = 12.5.sp) }
                                    } else {
                                        FilledTonalButton(
                                            onClick = { vm.pauseCommunitySwfDownload() },
                                            modifier = Modifier.weight(1f),
                                        ) { Text("⏸ 暂停${if (pct >= 0) " ($pct%)" else ""}", fontSize = 12.5.sp) }
                                    }
                                    OutlinedButton(
                                        onClick = { vm.cancelCommunitySwfDownload() },
                                    ) { Text("取消", color = AccentDanger, fontSize = 12.sp) }
                                } else {
                                    Button(
                                        onClick = { vm.downloadCommunitySwf(f, sendToWorkshop = true) },
                                        enabled = !vm.isBusy,
                                        modifier = Modifier.weight(1f),
                                    ) { Text("⬇️ 下载 ($mbText) 并转换", fontSize = 12.5.sp) }
                                }
                            }
                        }

                        if (card.isGroup && card.forms.any { !it.downloaded }) {
                            OutlinedButton(
                                onClick = { vm.downloadCommunityGroup(card.forms) },
                                enabled = !vm.isBusy,
                                modifier = Modifier.fillMaxWidth(),
                            ) { Text("⬇️ 连下双形态全部 SWF", fontSize = 12.sp) }
                        }
                    }
                }
            }
        }
    }

    val activePreview = previewBundleItem
    if (activePreview != null) {
        LocalBundleAnimationPreviewDialog(
            bundleFile = java.io.File(activePreview.bundlePath),
            title = activePreview.name,
            vm = vm,
            onInstallClick = { installDialogItem = activePreview },
            onDismiss = { previewBundleItem = null },
        )
    }

    val activeInstall = installDialogItem
    if (activeInstall != null) {
        InstallCompiledBundleDialog(
            item = activeInstall,
            vm = vm,
            onDismiss = { installDialogItem = null },
        )
    }
}

private fun formatBytesCompact(bytes: Long): String = when {
    bytes >= 1024L * 1024L -> "%.2f MB".format(bytes / (1024.0 * 1024.0))
    bytes >= 1024L -> "${bytes / 1024L} KB"
    else -> "$bytes B"
}

@Composable
private fun SwfDownloadProgressBar(
    prog: com.minakami.seerskin.core.CommunitySwfRepository.SwfDownloadProgress,
    onPause: () -> Unit,
    onResume: () -> Unit,
    onCancel: () -> Unit,
) {
    val hasTotal = prog.totalBytes > 0L
    val frac = if (hasTotal) (prog.downloadedBytes.toFloat() / prog.totalBytes.toFloat()).coerceIn(0f, 1f) else 0f
    val pct = (frac * 100f).toInt()
    val speedStr = if (prog.speedBytesPerSec > 0L) " · ${formatBytesCompact(prog.speedBytesPerSec)}/s" else ""
    val queueTag = if (prog.queueTotal > 1) " [${prog.queueIndex}/${prog.queueTotal}]" else ""

    Surface(
        color = Color(0xFF102038),
        tonalElevation = 4.dp,
        modifier = Modifier
            .fillMaxWidth()
            .border(BorderStroke(1.dp, if (prog.paused) AccentAmber else AccentTeal)),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    modifier = Modifier.weight(1f),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(
                        text = "${if (prog.paused) "⏸" else "⬇️"} ${prog.title}$queueTag",
                        fontWeight = FontWeight.Bold,
                        fontSize = 12.5.sp,
                        color = Color.White,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    if (prog.sourceId.isNotEmpty()) {
                        SmallBadge(prog.sourceId, AccentTeal, Color(0x2214B8A6))
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                    if (prog.paused) {
                        FilledTonalButton(
                            onClick = onResume,
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                            modifier = Modifier.height(30.dp),
                        ) { Text("▶ 继续", fontSize = 11.5.sp, color = Color(0xFF5EEAD4)) }
                    } else {
                        OutlinedButton(
                            onClick = onPause,
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                            modifier = Modifier.height(30.dp),
                        ) { Text("⏸ 暂停", fontSize = 11.5.sp, color = AccentAmber) }
                    }
                    OutlinedButton(
                        onClick = onCancel,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                        modifier = Modifier.height(30.dp),
                    ) { Text("✕ 取消", fontSize = 11.5.sp, color = AccentDanger) }
                }
            }

            if (hasTotal && (prog.downloadedBytes > 0L || prog.paused)) {
                LinearProgressIndicator(
                    progress = { frac },
                    color = if (prog.paused) AccentAmber else AccentTeal,
                    trackColor = Color(0xFF1E293B),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(6.dp)
                        .clip(RoundedCornerShape(99.dp)),
                )
            } else if (!prog.paused) {
                LinearProgressIndicator(
                    color = AccentTeal,
                    trackColor = Color(0xFF1E293B),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(6.dp)
                        .clip(RoundedCornerShape(99.dp)),
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = prog.statusText.ifEmpty { "正在下载..." },
                    fontSize = 11.sp,
                    color = if (prog.paused) AccentAmber else TextSec,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = if (hasTotal) {
                        "${formatBytesCompact(prog.downloadedBytes)} / ${formatBytesCompact(prog.totalBytes)} ($pct%)$speedStr"
                    } else {
                        "${formatBytesCompact(prog.downloadedBytes)}$speedStr"
                    },
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    color = Color(0xFFCBD5E1),
                )
            }
        }
    }
}

private fun resolveUriDisplayName(ctx: Context, uri: Uri): String {
    try {
        ctx.contentResolver.query(uri, null, null, null, null)?.use { c ->
            val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (idx >= 0 && c.moveToFirst()) {
                val nm = c.getString(idx)
                if (!nm.isNullOrBlank()) return nm
            }
        }
    } catch (_: Throwable) {
    }
    return uri.lastPathSegment?.substringAfterLast('/')?.ifBlank { "custom.swf" } ?: "custom.swf"
}
