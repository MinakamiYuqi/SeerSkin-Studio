package com.minakami.seerskin.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import android.provider.Settings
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
                    IconButton(onClick = { vm.showNoticeDialog = true }) {
                        Icon(Icons.Default.Campaign, contentDescription = "公告", tint = Color(0xFFFDE68A))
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
                        BadgedBox(badge = {
                            if (totalActive > 0) {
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
                        color = Color(0xFF2B2112),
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
                                color = Color(0xFFFDE68A),
                            )
                        }
                    }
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
        TabRow(selectedTabIndex = sub, containerColor = BgElev, contentColor = AccentBlue) {
            Tab(selected = sub == 0, onClick = { vm.selectedManageSubTab = 0 }, text = { Text("📦 已生效 ($totalActive)", fontSize = 12.5.sp) })
            Tab(selected = sub == 1, onClick = { vm.selectedManageSubTab = 1 }, text = { Text("🛡️ 权限设置", fontSize = 12.5.sp) })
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
    var dontShow by remember { mutableStateOf(vm.hideNoticeNextTime) }
    val bannerBmp = rememberAssetBitmap("notice_banner.jpg")

    Dialog(
        onDismissRequest = { vm.dismissNotice(dontShow) },
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .widthIn(max = 520.dp)
                .fillMaxWidth(0.92f)
                .wrapContentHeight(),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
        ) {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(195.dp)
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
                                    0.0f to Color(0xEE0A0F1E),
                                    0.55f to Color(0xAA0A0F1E),
                                    1.0f to Color(0x180A0F1E),
                                )
                            )
                            .padding(16.dp),
                        contentAlignment = Alignment.CenterStart,
                    ) {
                        Column(Modifier.fillMaxWidth(0.68f)) {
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
                            Spacer(Modifier.height(6.dp))
                            Text(
                                "欢迎使用赛尔号安卓换肤工作台 ✨",
                                color = Color.White,
                                fontWeight = FontWeight.ExtraBold,
                                fontSize = 16.sp,
                                lineHeight = 21.sp,
                            )
                            Spacer(Modifier.height(6.dp))
                            Text(
                                "作者：Minakami佑栖 & 哈基米 (Gemini)",
                                color = Color(0xFFFDE68A),
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                }

                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        "• 免费本地离线：仅修改手机本地 YooAsset 缓存，首次写入自动备份官方原包，随时可「一键全部还原官方」。",
                        fontSize = 12.5.sp,
                        color = TextSec,
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 免强装 Shizuku：内置本机无线调试配对，同时自动兼容 Shizuku 与 Root，按引导 30 秒即可读写游戏目录。",
                        fontSize = 12.5.sp,
                        color = TextSec,
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 演出倍速与防卡顿（v1.1.4 升级）：「自制工坊 → 演出倍速」默认采用 720p·30fps 流畅重编码 + moov 前置（含模拟器 EGL 兼容回退），并自动识别旧版无损改头包提示一键升级，彻底解决卡顿与残影。",
                        fontSize = 12.5.sp,
                        color = TextSec,
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 苏摩小屋 & 群星牌 & 透明动图 GIF 表情包（v1.4.0 超级更新）：新增底部「苏摩」与「群星牌」双主页！支持 73 只团子互换、68 只总骨架 9 部件「贴贴混血」捏团子 DIY 与分享码、随机台词编辑、4 套 3D 棋盘、24 位小小精灵与顶配 DIY 组装（特效壳 + 虚拟 CV + 大招影院 + 任意音频替换）、410 张卡面/异画与 55 位英雄换肤；更内置端侧纯透明底循环 GIF / PNG 表情包录制（可加可爱气泡台词），一键存手机相册并直接发给 QQ/微信群友！",
                        fontSize = 12.5.sp,
                        color = Color(0xFFF9A8D4),
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 原生 Flash .swf 矢量编译器 & 玩家自制展厅（v1.3.0 重磅同步）：「工坊 → ⚡ Flash .swf」内置纯手机端 Skia 矢量引擎（支持官服 F 端序号一键拉取复活绝版空壳/8K矢量重制老精灵，支持本地 .swf 导入、DoABC 命中帧识别、宽屏黑幕全屏延展、60FPS 试看与 4K/8K ASTC_5x5 一键装入）；「🎭 玩家自制」内置 23 款经典未和谐/玩家魔改预览与云端按需下载（含混圆天尊双形态卡内切换与 15 款 B站UP主 索子黄金葱署名）！",
                        fontSize = 12.5.sp,
                        color = Color(0xFF7DD3FC),
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 演出实时预览与全分类图鉴（v1.2.2）：支持图鉴内直接点击「🎬 演出」观看 FTRuntime 60FPS、Spine 4.0 与技能视频演出；补齐全部 12 项图鉴筛选、25 条特殊建模备注与关键词搜索、特殊建模一键批量拉取。",
                        fontSize = 12.5.sp,
                        color = AccentTeal,
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 特殊/隐藏图鉴与真身截图（v1.2.1）：新增「🌟 特殊/隐藏」专属筛选与 6 大子标签，自动反查中文名、原生渲染第 0 帧真身缩略图、识别 43 个无演出空壳模型及活动号实调冲突，图鉴默认倒序查看并支持正/倒序切换！",
                        fontSize = 12.5.sp,
                        color = TextSec,
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 手动/自动拉取缓存（v1.2.0）：「自由换肤」新增官服 CDN 手动拉取缓存（支持隐藏/测试序号批量拉取），换肤遇到未缓存精灵自动从官服下载并自动解析复用本体 real_id！",
                        fontSize = 12.5.sp,
                        color = TextSec,
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 跨架构改调用（v1.1.0 新增）：「多形态改调用」内置帝皇之戎 #4950 → #1400871 快捷模板，自动注入 5 条演出路由，变形前后双形态均可完整演出。",
                        fontSize = 12.5.sp,
                        color = TextSec,
                        lineHeight = 18.sp,
                    )
                    Text(
                        "• 彩蛋合集：「自制工坊 → ✨ 作者自制」内置东辉 / 盖亚 / 嬴政 3 款奶龙魔改皮肤，手机端实时无损合成高清 ASTC 贴图与专属头像！",
                        fontSize = 12.5.sp,
                        color = TextSec,
                        lineHeight = 18.sp,
                    )
                    HorizontalDivider(color = BorderBlue, modifier = Modifier.padding(vertical = 4.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.clickable { dontShow = !dontShow },
                        ) {
                            Checkbox(checked = dontShow, onCheckedChange = { dontShow = it })
                            Text("下次启动不再自动弹出", fontSize = 12.sp, color = TextSec)
                        }
                        Button(onClick = { vm.dismissNotice(dontShow) }) {
                            Text("开始使用")
                        }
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
    var syncHead by remember { mutableStateOf(true) }
    var pairTransform by remember { mutableStateOf(true) }
    var searchQuery by remember { mutableStateOf("") }
    var filterMode by remember { mutableStateOf("cached") } // cached | special | spine | skin | transform | all
    var specialSubFilter by remember { mutableStateOf("all") } // all | 5000 | 10000 | duel | shadow | noanim
    var displayLimit by remember { mutableIntStateOf(120) }
    var previewDialogPet by remember { mutableStateOf<Pair<String, AndroidSkinEngine.PetCatalogItem?>?>(null) }
    var animPreviewPid by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(vm.pendingCatalogSearch) {
        val q = vm.pendingCatalogSearch
        if (!q.isNullOrEmpty()) {
            filterMode = "all"
            searchQuery = q
            displayLimit = 120
            vm.pendingCatalogSearch = null
        }
    }

    val targetItem = remember(targetPid, vm.catalog) { vm.catalog.firstOrNull { it.id == targetPid.trim() } }
    val skinItem = remember(skinPid, vm.catalog) { vm.catalog.firstOrNull { it.id == skinPid.trim() } }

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
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("自由换肤", fontWeight = FontWeight.Bold, fontSize = 16.sp, color = TextPrimary)
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                PetAvatarBox(
                                    pid = targetPid.trim(),
                                    item = targetItem,
                                    vm = vm,
                                    boxSize = 40.dp,
                                    onClick = if (targetPid.trim().isNotEmpty()) {
                                        { previewDialogPet = targetPid.trim() to targetItem }
                                    } else {
                                        null
                                    },
                                )
                                Text(
                                    text = targetItem?.name ?: "目标预览",
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = TextSec,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            OutlinedTextField(
                                value = targetPid,
                                onValueChange = { targetPid = it },
                                label = { Text("目标精灵 ID") },
                                placeholder = { Text("如 4422") },
                                singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                supportingText = {
                                    Text(
                                        targetItem?.let { describeItemShort(it) } ?: "输入或下方点选",
                                        maxLines = 2,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                },
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                PetAvatarBox(
                                    pid = skinPid.trim(),
                                    item = skinItem,
                                    vm = vm,
                                    boxSize = 40.dp,
                                    onClick = if (skinPid.trim().isNotEmpty()) {
                                        { previewDialogPet = skinPid.trim() to skinItem }
                                    } else {
                                        null
                                    },
                                )
                                Text(
                                    text = skinItem?.name ?: "皮肤预览",
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = TextSec,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            OutlinedTextField(
                                value = skinPid,
                                onValueChange = { skinPid = it },
                                label = { Text("皮肤外观 ID") },
                                placeholder = { Text("如 4468") },
                                singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                supportingText = {
                                    Text(
                                        skinItem?.let { describeItemShort(it, forSkin = true) } ?: "未缓存也可自动拉取",
                                        maxLines = 2,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                },
                                modifier = Modifier.fillMaxWidth(),
                            )
                        }
                    }

                    if (targetItem != null && targetItem.transform > 0) {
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
                                "检测到变形双形态（#${targetItem.transform}），同时联动替换",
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
                        Button(
                            onClick = { vm.performSwap(targetPid, skinPid, syncHead, pairTransform) },
                            enabled = vm.gameValid && !vm.isBusy,
                        ) {
                            Icon(Icons.Default.Bolt, null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("立即执行换肤")
                        }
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
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("📥 手动下载精灵缓存（含隐藏 / 测试序号）", fontWeight = FontWeight.Bold, fontSize = 14.sp, color = AccentTeal)
                    OutlinedTextField(
                        value = cachePidsInput,
                        onValueChange = { cachePidsInput = it },
                        label = { Text("输入精灵序号（逗号或空格分隔）") },
                        placeholder = { Text("如 15003, 5357, 15823") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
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
                            enabled = vm.gameValid && !vm.isBusy,
                        ) {
                            Text("从官服拉取缓存", fontSize = 12.5.sp)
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
                    placeholder = { Text("搜索本地图鉴（中文名/序号/备注，如 雷伊 / 废案 / 5357）") },
                    leadingIcon = { Icon(Icons.Default.Search, null) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    LazyRow(
                        modifier = Modifier.weight(1f),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        val tabs = listOf(
                            "cached" to "已缓存",
                            "uncached" to "未缓存",
                            "special" to "🌟 特殊/隐藏",
                            "spine" to "✨ Spine演出",
                            "skin" to "精灵皮肤",
                            "transform" to "含变形",
                            "boss" to "活动/BOSS",
                            "real_id" to "复用原模型",
                            "ui_flypet" to "UI飞宠",
                            "config_only" to "仅配置",
                            "noanim" to "无演出空壳",
                            "all" to "全部",
                        )
                        items(tabs, key = { it.first }) { (key, lbl) ->
                            FilterChip(
                                selected = filterMode == key,
                                onClick = {
                                    filterMode = key
                                    displayLimit = 120
                                },
                                label = { Text(lbl, fontSize = 11.5.sp, maxLines = 1) },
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

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                OutlinedButton(
                    onClick = onPickTarget,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    modifier = Modifier.weight(1f),
                ) { Text("设为目标", fontSize = 12.sp) }
                FilledTonalButton(
                    onClick = onPickSkin,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    modifier = Modifier.weight(1f),
                ) { Text("设为皮肤", fontSize = 12.sp) }
                if (!pet.isEmptyShell && !pet.isConfigOnly && !pet.isUiFlypet) {
                    OutlinedButton(
                        onClick = onPreviewAnim,
                        enabled = vm.gameValid,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("🎬", fontSize = 12.sp) }
                }
                if (!pet.cached && pet.modelKind != "real_id" && !pet.isEmptyShell && !pet.isConfigOnly && !pet.isUiFlypet) {
                    OutlinedButton(
                        onClick = onPullCache,
                        enabled = vm.gameValid && !vm.isBusy,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("拉取", fontSize = 12.sp) }
                }
                if (pet.migratedTo.isNotEmpty()) {
                    OutlinedButton(
                        onClick = { onJumpMigrated(pet.migratedTo) },
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("↪ #${pet.migratedTo}", fontSize = 11.5.sp, color = AccentTeal) }
                }
                if (pet.canFlashRevive) {
                    OutlinedButton(
                        onClick = { onFlashRevive(pet.id) },
                        enabled = !vm.isBusy,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) { Text("✨ 复活", fontSize = 11.5.sp, color = AccentAmber) }
                }
                if (pet.canFlashRemaster) {
                    OutlinedButton(
                        onClick = { onFlashRemaster(pet.id) },
                        enabled = !vm.isBusy,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    ) {
                        Text(
                            if (pet.remasterRecommended) "💎 8K推荐" else "💎 重制",
                            fontSize = 11.5.sp,
                            color = if (pet.remasterRecommended) Color(0xFF38BDF8) else TextSec,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun WorkshopTab(vm: StudioViewModel) {
    // Keep ✨ 作者自制 as the last subtab (consistent with PC SeerSkin Studio)
    val subTab = vm.selectedWorkshopSubTab
    val tabs = listOf(
        "🎬 演出倍速",
        "🧬 多形态改调用",
        "⚡ Flash .swf",
        "🎭 玩家自制",
        "头像 / 图集",
        "✨ 作者自制",
    )

    Column(Modifier.fillMaxSize()) {
        ScrollableTabRow(
            selectedTabIndex = subTab,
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
            0 -> PetVideosSpeedSubTab(vm)
            1 -> SpecialCallSubTab(vm)
            2 -> SwfWorkshopSubTab(vm)
            3 -> CommunitySwfSubTab(vm)
            4 -> CustomImportSubTab(vm)
            5 -> BuiltinAuthorSkinsSubTab(vm)
        }
    }
}

@Composable
private fun PetVideosSpeedSubTab(vm: StudioViewModel) {
    var syncTimeline by remember { mutableStateOf(true) }
    var reencodeSmooth by remember { mutableStateOf(true) }
    var replaceTargetPid by remember { mutableStateOf<String?>(null) }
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
                    colors = CardDefaults.cardColors(containerColor = Color(0xFF2B2112)),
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
                OutlinedTextField(
                    value = targetPid,
                    onValueChange = { targetPid = it },
                    label = { Text("目标精灵 ID（如 4950）") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = realId,
                    onValueChange = { realId = it },
                    label = { Text("借用本体模型 RealId（如 1400871）") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = transformId,
                    onValueChange = { transformId = it },
                    label = { Text("借用变形模型 Transform（可选，如 2900871）") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth(),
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

    val headPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) vm.injectCustomHeadFromUri(headPid, uri)
    }
    val atlasPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) vm.applyCustomAtlasFromUri(atlasPid, uri)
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
                Text("1. 自定义 PNG/JPG 头像注入", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Text(
                    "直接从手机相册选择任意图片，自动缩放至 200×200 并编码为原生 ASTC_6x6 写回 DefaultPackage。",
                    fontSize = 12.5.sp,
                    color = TextSec,
                )
                OutlinedTextField(
                    value = headPid,
                    onValueChange = { headPid = it },
                    label = { Text("目标精灵序号（如 4422）") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth(),
                )
                Button(
                    onClick = {
                        if (headPid.trim().isEmpty()) return@Button
                        headPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                    },
                    enabled = vm.gameValid && headPid.isNotBlank() && !vm.isBusy,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.Image, null)
                    Spacer(Modifier.width(6.dp))
                    Text("从相册选择图片并写入头像")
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
                OutlinedTextField(
                    value = atlasPid,
                    onValueChange = { atlasPid = it },
                    label = { Text("目标精灵序号（如 4468 / 1400727）") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth(),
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
                        Button(
                            onClick = { vm.applyBuiltinSkin(sk.id, sk.title, syncHead) },
                            enabled = vm.gameValid && !vm.isBusy,
                            modifier = Modifier.fillMaxWidth(),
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

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("当前已生效修改（${grouped.size} 项）", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    FilledTonalButton(
                        onClick = { vm.reloadAllInactive() },
                        enabled = vm.gameValid && inactiveCount > 0 && !vm.isBusy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(Icons.Default.Refresh, null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(4.dp))
                        Text(if (inactiveCount > 0) "重载失效项 ($inactiveCount)" else "全部生效中", fontSize = 12.sp)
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
                                    (if (isVideo) "🎬 " else "") + "#$pid ${vm.engine.getPetName(pid)} ← ${first.skinLabel}",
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
                            OutlinedButton(
                                onClick = { vm.reloadOne(pid, isVideo) },
                                enabled = vm.gameValid && !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                            ) {
                                Text("🔄 重载", fontSize = 12.sp)
                            }
                            Spacer(Modifier.width(8.dp))
                            OutlinedButton(
                                onClick = { vm.restoreOne(pid, isVideo) },
                                enabled = vm.gameValid && !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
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
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("🍡 苏摩 / 🃏 群星牌已生效（${vm.activeModes.size} 项）", fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = AccentPurple)
                    TextButton(
                        enabled = vm.gameValid && !vm.isBusy,
                        onClick = { vm.restoreAllModes() },
                    ) { Text("↩️ 全部还原", color = AccentDanger, fontSize = 12.sp) }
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
                        color = Color(0xFF2B2112),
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
        mutableIntStateOf(if (vm.swfPreferredZoom >= 1.95f) 8192 else 4096)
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
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedTextField(
                            value = officialPidInput,
                            onValueChange = { officialPidInput = it },
                            label = { Text("官服序号（如 5357 / 5012）") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            modifier = Modifier.weight(1f),
                        )
                        Button(
                            onClick = { vm.fetchOfficialSwfAndLoad(officialPidInput, isSkin = officialIsSkin, preset8k = true) },
                            enabled = !vm.isBusy && officialPidInput.isNotBlank(),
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
                                color = Color(0xFF2B2112),
                                shape = RoundedCornerShape(8.dp),
                                border = BorderStroke(1.dp, Color(0x66F59E0B)),
                            ) {
                                Text(
                                    "⚠️ ${inspect.remasterHint}",
                                    fontSize = 11.5.sp,
                                    color = Color(0xFFFDE68A),
                                    modifier = Modifier.padding(10.dp),
                                    lineHeight = 16.sp,
                                )
                            }
                        } else {
                            Text(inspect.remasterHint, fontSize = 12.sp, color = TextSec, lineHeight = 17.sp)
                        }

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                            OutlinedButton(
                                onClick = { zoomVal = 1.5f; maxAtlas = 4096 },
                                modifier = Modifier.weight(1f),
                            ) { Text("⚡ 标准超清 (1.5x · 4K)", fontSize = 11.5.sp, maxLines = 1) }
                            FilledTonalButton(
                                onClick = { zoomVal = 2.0f; maxAtlas = 8192 },
                                modifier = Modifier.weight(1f),
                            ) { Text("💎 8K 重制 (2.0x · 8K)", fontSize = 11.5.sp, maxLines = 1) }
                        }

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedTextField(
                                value = outputName,
                                onValueChange = { outputName = it },
                                label = { Text("输出成品名") },
                                singleLine = true,
                                modifier = Modifier.weight(1.2f),
                            )
                            OutlinedTextField(
                                value = alignPid,
                                onValueChange = { alignPid = it },
                                label = { Text("对齐站位 ID（可空）") },
                                placeholder = { Text("如 5357") },
                                singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                modifier = Modifier.weight(1f),
                            )
                        }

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

    Dialog(onDismissRequest = onDismiss) {
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, AccentTeal),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("🧩 将成品装入游戏精灵", fontWeight = FontWeight.ExtraBold, fontSize = 15.5.sp, color = TextPrimary)
                Text("成品：${item.name}（${item.atlasSize}px · ASTC_5x5）", fontSize = 12.sp, color = TextSec)
                OutlinedTextField(
                    value = targetPid,
                    onValueChange = { targetPid = it },
                    label = { Text("目标精灵或皮肤序号（如 5357 / 3788 / 290003788）") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.fillMaxWidth(),
                )
                if (item.headPath.isNotEmpty()) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.clickable { syncHead = !syncHead },
                    ) {
                        Checkbox(checked = syncHead, onCheckedChange = { syncHead = it })
                        Text("同步写入 200×200 专属头像", fontSize = 12.5.sp, color = TextPrimary)
                    }
                }
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = onDismiss, modifier = Modifier.weight(1f)) { Text("取消") }
                    Button(
                        onClick = {
                            onDismiss()
                            vm.installCompiledSwfToPet(item, targetPid, syncHead)
                        },
                        enabled = targetPid.isNotBlank() && !vm.isBusy,
                        modifier = Modifier.weight(1.2f),
                    ) { Text("确认装入游戏") }
                }
            }
        }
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
                            fontSize = 15.sp,
                            color = TextPrimary,
                        )
                        OutlinedButton(
                            onClick = { vm.refreshCommunitySwf(remote = true) },
                            enabled = !vm.isBusy,
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                        ) { Text("🔄 同步云端", fontSize = 11.5.sp) }
                    }
                    Text(
                        "仅内置轻量预览图，41 MB 原始 SWF 按需从 GitHub/CDN 镜像拉取并校验 SHA-256，支持双形态卡内切换与手机端原生矢量编译。",
                        fontSize = 12.sp,
                        color = TextSec,
                        lineHeight = 17.sp,
                    )
                    OutlinedTextField(
                        value = searchQuery,
                        onValueChange = { searchQuery = it },
                        label = { Text("搜索皮肤 / 索子黄金葱 / 序号（如 3788）") },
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
            val previewBmp = rememberAssetBitmap("community_swf/previews/${f.id}.jpg")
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
                            Text(f.summary, fontSize = 12.sp, color = TextSec, lineHeight = 17.sp)
                        }

                        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (f.compiledBundle.isNotEmpty()) {
                                val cb = vm.compiledSwfBundles.firstOrNull { it.bundleFilename == f.compiledBundle }
                                OutlinedButton(
                                    onClick = { if (cb != null) previewBundleItem = cb },
                                    modifier = Modifier.weight(1f),
                                ) { Text("🎬 试看", fontSize = 12.sp) }
                                Button(
                                    onClick = {
                                        if (cb != null && f.targetPid.isNotEmpty()) {
                                            vm.installCompiledSwfToPet(cb, f.targetPid, syncHead = true)
                                        } else if (cb != null) {
                                            installDialogItem = cb
                                        }
                                    },
                                    enabled = vm.gameValid && !vm.isBusy,
                                    modifier = Modifier.weight(1.3f),
                                ) { Text("⚡ 装入 #${f.targetPid.ifEmpty { "精灵" }}", fontSize = 12.sp) }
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
                                Button(
                                    onClick = { vm.downloadCommunitySwf(f, sendToWorkshop = true) },
                                    enabled = !vm.isBusy,
                                    modifier = Modifier.weight(1f),
                                ) { Text("⬇️ 下载 ($mbText) 并转换", fontSize = 12.5.sp) }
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
