package com.minakami.seerskin.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Build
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
    var selectedTab by remember { mutableIntStateOf(0) }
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
                    onClick = { selectedTab = 0 },
                    icon = { Icon(Icons.Default.AutoAwesome, null) },
                    label = { Text("自由换肤") },
                )
                NavigationBarItem(
                    selected = selectedTab == 1,
                    onClick = { selectedTab = 1 },
                    icon = { Icon(Icons.Default.Palette, null) },
                    label = { Text("自制工坊") },
                )
                NavigationBarItem(
                    selected = selectedTab == 2,
                    onClick = { selectedTab = 2 },
                    icon = {
                        val activePetCount = remember(vm.activeSwaps) {
                            vm.activeSwaps.map { it.targetPid }.distinct().size
                        }
                        BadgedBox(badge = {
                            if (activePetCount > 0) {
                                Badge { Text("$activePetCount") }
                            }
                        }) {
                            Icon(Icons.Default.Inventory2, null)
                        }
                    },
                    label = { Text("已生效") },
                )
                NavigationBarItem(
                    selected = selectedTab == 3,
                    onClick = { selectedTab = 3 },
                    icon = { Icon(Icons.Default.Shield, null) },
                    label = { Text("权限设置") },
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
                            .clickable { selectedTab = 3 },
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 9.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(Icons.Default.Warning, null, tint = AccentAmber, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(8.dp))
                            Text(
                                text = "当前权限：${vm.storageMode.label} — 点此前往「权限设置」一键开启",
                                fontSize = 12.sp,
                                color = Color(0xFFFDE68A),
                            )
                        }
                    }
                }

                when (selectedTab) {
                    0 -> SwapCatalogTab(vm)
                    1 -> WorkshopTab(vm)
                    2 -> ActiveSwapsTab(vm)
                    3 -> SettingsAuthTab(vm)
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
                    ) {
                        Column(
                            modifier = Modifier.padding(24.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            CircularProgressIndicator(color = AccentBlue)
                            Spacer(Modifier.height(14.dp))
                            Text(
                                vm.busyMessage.ifEmpty { "处理中，请稍候..." },
                                color = TextPrimary,
                                fontSize = 13.5.sp,
                            )
                        }
                    }
                }
            }
        }
    }

    if (vm.showNoticeDialog) {
        NoticeModalDialog(vm)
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
                                    "SeerSkin Studio Android v1.0",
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

@Composable
private fun SwapCatalogTab(vm: StudioViewModel) {
    var targetPid by remember { mutableStateOf("") }
    var skinPid by remember { mutableStateOf("") }
    var syncHead by remember { mutableStateOf(true) }
    var pairTransform by remember { mutableStateOf(true) }
    var searchQuery by remember { mutableStateOf("") }
    var filterMode by remember { mutableStateOf("cached") } // cached | all | skin | transform

    val targetItem = remember(targetPid, vm.catalog) { vm.catalog.firstOrNull { it.id == targetPid.trim() } }
    val skinItem = remember(skinPid, vm.catalog) { vm.catalog.firstOrNull { it.id == skinPid.trim() } }

    val filtered = remember(vm.catalog, searchQuery, filterMode) {
        val q = searchQuery.trim().lowercase()
        vm.catalog.asSequence()
            .filter {
                when (filterMode) {
                    "cached" -> it.cached
                    "skin" -> it.isSkinRange
                    "transform" -> it.transform > 0
                    else -> true
                }
            }
            .filter { q.isEmpty() || it.id.contains(q) || it.name.lowercase().contains(q) }
            .take(120)
            .toList()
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
                    Text("自由换肤", fontWeight = FontWeight.Bold, fontSize = 16.sp, color = TextPrimary)
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        OutlinedTextField(
                            value = targetPid,
                            onValueChange = { targetPid = it },
                            label = { Text("目标精灵 ID") },
                            placeholder = { Text("如 4422") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            supportingText = {
                                Text(targetItem?.let { "${it.name}${if (it.cached) " · 已缓存" else " · 未缓存"}" } ?: "输入或下方点选")
                            },
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = skinPid,
                            onValueChange = { skinPid = it },
                            label = { Text("皮肤外观 ID") },
                            placeholder = { Text("如 4468") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            supportingText = {
                                Text(skinItem?.let { "${it.name}${if (it.cached) " · 已缓存" else " · 未缓存"}" } ?: "本地已缓存即可")
                            },
                            modifier = Modifier.weight(1f),
                        )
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
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = searchQuery,
                    onValueChange = { searchQuery = it },
                    placeholder = { Text("搜索本地实时图鉴（共 ${vm.catalog.size} 只，输入中文名或序号）") },
                    leadingIcon = { Icon(Icons.Default.Search, null) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf(
                        "cached" to "仅已缓存",
                        "all" to "全部",
                        "skin" to "皮肤/特殊",
                        "transform" to "含变形",
                    ).forEach { (key, lbl) ->
                        FilterChip(
                            selected = filterMode == key,
                            onClick = { filterMode = key },
                            label = { Text(lbl, fontSize = 12.sp) },
                        )
                    }
                }
            }
        }

        if (filtered.isEmpty()) {
            item {
                Text(
                    if (!vm.gameValid) "请先在右下角「权限设置」完成授权以读取本地图鉴。"
                    else "没有匹配的精灵（可切换到「全部」或先在游戏图鉴中查看精灵以生成本地缓存）。",
                    color = TextSec,
                    fontSize = 13.sp,
                    modifier = Modifier.padding(16.dp),
                )
            }
        } else {
            items(filtered, key = { it.id }) { pet ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    pet.name,
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 14.sp,
                                    color = TextPrimary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                Spacer(Modifier.width(6.dp))
                                Text("#${pet.id}", fontSize = 12.sp, color = TextSec, fontFamily = FontFamily.Monospace)
                            }
                            Spacer(Modifier.height(3.dp))
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                if (pet.cached) {
                                    SmallBadge("已缓存", Color(0xFF4ADE80), Color(0x224ADE80))
                                }
                                if (pet.transform > 0) {
                                    SmallBadge("变形 #${pet.transform}", AccentTeal, Color(0x2214B8A6))
                                }
                            }
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            OutlinedButton(
                                onClick = { targetPid = pet.id },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) { Text("设为目标", fontSize = 12.sp) }
                            FilledTonalButton(
                                onClick = { skinPid = pet.id },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) { Text("设为皮肤", fontSize = 12.sp) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun WorkshopTab(vm: StudioViewModel) {
    // Subtab 0: Custom Head & Atlas Import; Subtab 1 (placed last): Author-made Skins
    var subTab by remember { mutableIntStateOf(0) }

    Column(Modifier.fillMaxSize()) {
        TabRow(selectedTabIndex = subTab, containerColor = BgElev) {
            Tab(selected = subTab == 0, onClick = { subTab = 0 }, text = { Text("自定义头像 / 图集") })
            Tab(selected = subTab == 1, onClick = { subTab = 1 }, text = { Text("✨ 作者自制") })
        }
        when (subTab) {
            0 -> CustomImportSubTab(vm)
            1 -> BuiltinAuthorSkinsSubTab(vm)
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
        vm.activeSwaps.groupBy { it.targetPid }.entries.toList()
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("当前已生效换肤（${grouped.size} 项）", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Button(
                    onClick = { vm.restoreAll() },
                    enabled = vm.gameValid && vm.activeSwaps.isNotEmpty() && !vm.isBusy,
                    colors = ButtonDefaults.buttonColors(containerColor = AccentDanger),
                ) {
                    Text("↩️ 一键全部还原官方", fontSize = 12.5.sp)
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
            items(grouped, key = { it.key }) { (pid, recs) ->
                val first = recs.first()
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(
                                "#$pid ${vm.engine.getPetName(pid)} ← ${first.skinLabel}",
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
                        OutlinedButton(
                            onClick = { vm.restoreOne(pid) },
                            enabled = vm.gameValid && !vm.isBusy,
                        ) {
                            Text("还原", color = AccentDanger, fontSize = 12.sp)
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
                        Text("SeerSkin Studio Android v1.0", color = Color(0xFF93C5FD), fontSize = 11.sp, fontWeight = FontWeight.Bold)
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
                    "无需分屏：① 点下方蓝色按钮（开启通知栏配对并独立窗口打开「开发者选项」） → ② 开启「无线调试」并点「使用配对码配对设备」 → ③ 保持弹窗不关，直接下拉手机通知栏输入 6 位配对码发送即可自动连接！\n如偏好分屏，系统设置已独立窗口打开，可在最近任务中直接与本软件分屏后手动填入下方。",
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
                    Text(if (devEnabled) "免分屏：通知栏配对 + 打开开发者选项" else "先去「关于本机」开启开发者模式")
                }
                OutlinedButton(
                    onClick = { openDeveloperOptionsInNewWindow(ctx) },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Default.Settings, null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(if (devEnabled) "仅在独立窗口打开「开发者选项」（支持分屏）" else "尝试直接打开「开发者选项」")
                }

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

                OutlinedTextField(
                    value = connectPort,
                    onValueChange = { connectPort = it },
                    label = { Text("无线调试连接端口（可选，已配对/模拟器填 5555）") },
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
    val flags = Intent.FLAG_ACTIVITY_NEW_TASK or
        Intent.FLAG_ACTIVITY_MULTIPLE_TASK or
        Intent.FLAG_ACTIVITY_LAUNCH_ADJACENT
    val infoIntent = Intent(Settings.ACTION_DEVICE_INFO_SETTINGS).addFlags(flags)
    try {
        ctx.applicationContext.startActivity(infoIntent)
    } catch (_: Throwable) {
        val fallback = Intent(Settings.ACTION_SETTINGS).addFlags(flags)
        ctx.applicationContext.startActivity(fallback)
    }
}

private fun openDeveloperOptionsInNewWindow(ctx: Context) {
    // Launch System Settings in a completely separate Recents task window so users can split-screen
    // Settings alongside SeerSkin Studio (never merged into SeerSkin Studio's own task stack).
    if (!isDeveloperOptionsEnabled(ctx)) {
        openDeviceInfoInNewWindow(ctx)
        return
    }
    val flags = Intent.FLAG_ACTIVITY_NEW_TASK or
        Intent.FLAG_ACTIVITY_MULTIPLE_TASK or
        Intent.FLAG_ACTIVITY_LAUNCH_ADJACENT
    val devIntent = Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS).addFlags(flags)
    try {
        ctx.applicationContext.startActivity(devIntent)
    } catch (_: Throwable) {
        val fallback = Intent(Settings.ACTION_SETTINGS).addFlags(flags)
        ctx.applicationContext.startActivity(fallback)
    }
}
