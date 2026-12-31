package com.minakami.seerskin.ui

import android.graphics.Bitmap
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.minakami.seerskin.core.ModesEngine
import com.minakami.seerskin.core.StyleTables
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Android v1.7.0 Unified Style & Scene Studio:
 *  0) 🃏 动态名片 / 头像 / 框 / 81 表情（静态一键升动态 + 手势裁剪相册换图）
 *  1) 🔮 刻印品质（3,848 枚刻印可视化 6 档底色修改 + 同名多 ID 自动同步）
 *  2) 🏟️ 实机对战背景（Scene_SC_PVE 全屏 2D 壁纸手势裁剪替换 + 一键还原 3D 擂台）
 *  3) 🎵 主页背景 & BGM（3 套动态背景壁纸/互换 + 专属/全游戏 BGM 本地音乐直替）
 */
@Composable
fun StyleStudioSubTab(vm: StudioViewModel) {
    LaunchedEffect(vm.gameValid) {
        if (vm.gameValid) vm.loadStyleStudio()
    }

    var section by remember { mutableIntStateOf(vm.selectedStyleSection) }
    LaunchedEffect(vm.selectedStyleSection) {
        if (section != vm.selectedStyleSection) section = vm.selectedStyleSection
    }
    val snap = vm.styleSnapshot

    // Shared touch crop state
    var pendingCropTitle by remember { mutableStateOf("") }
    var pendingCropBitmap by remember { mutableStateOf<Bitmap?>(null) }
    var pendingCropW by remember { mutableIntStateOf(512) }
    var pendingCropH by remember { mutableIntStateOf(512) }
    var pendingCropCallback by remember { mutableStateOf<((Bitmap) -> Unit)?>(null) }

    val imagePicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) {
            val bmp = vm.decodeBitmapFromUriPublic(uri)
            if (bmp != null) {
                pendingCropBitmap = bmp
            } else {
                vm.showSnack("无法读取所选图片，请换一张再试")
            }
        }
    }

    fun launchCroppedPick(title: String, tw: Int, th: Int, onCropped: (Bitmap) -> Unit) {
        pendingCropTitle = title
        pendingCropW = tw
        pendingCropH = th
        pendingCropCallback = onCropped
        imagePicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
    }

    pendingCropBitmap?.let { srcBmp ->
        StyleImageCropDialog(
            title = pendingCropTitle,
            sourceBitmap = srcBmp,
            targetWidth = pendingCropW,
            targetHeight = pendingCropH,
            onDismiss = {
                pendingCropBitmap = null
                if (!srcBmp.isRecycled) srcBmp.recycle()
            },
            onConfirm = { cropped ->
                pendingCropBitmap = null
                if (!srcBmp.isRecycled) srcBmp.recycle()
                pendingCropCallback?.invoke(cropped)
            },
        )
    }

    Column(Modifier.fillMaxSize()) {
        // Section pills
        LazyRow(
            modifier = Modifier
                .fillMaxWidth()
                .background(BgElev)
                .padding(horizontal = 10.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            val pills = listOf(
                0 to "🃏 名片/玩家头像/表情",
                1 to "🔮 刻印贴图&品质",
                2 to "💥 战斗结算排版",
                3 to "🖼️ 立绘&专属框",
                4 to "🎙️ 配音&看板语音",
                5 to "🏟️ 实机对战背景",
                6 to "🎵 主页背景&视频BGM",
                7 to "🔭 周更透视镜",
                8 to "👔 赛尔装扮&坐骑",
            )
            items(pills) { (idx, label) ->
                FilterChip(
                    selected = section == idx,
                    onClick = { section = idx; vm.selectedStyleSection = idx },
                    label = { Text(label, fontSize = 12.5.sp, fontWeight = if (section == idx) FontWeight.Bold else FontWeight.Normal) },
                )
            }
        }

        if (!vm.gameValid) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text("请先在「管理 → 权限设置」开启游戏目录权限", color = TextSec, fontSize = 13.sp)
            }
            return
        }
        if (snap == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    CircularProgressIndicator(modifier = Modifier.size(30.dp))
                    Text(if (vm.styleLoading) "正在解析刻印、名片与音画配置..." else "点击加载数据", color = TextSec, fontSize = 12.5.sp)
                    if (!vm.styleLoading) {
                        FilledTonalButton(onClick = { vm.loadStyleStudio(force = true) }) { Text("重新加载") }
                    }
                }
            }
            return
        }

        when (section) {
            0 -> ProfileAndEmojiSection(vm, snap, ::launchCroppedPick)
            1 -> MintmarkRaritySection(vm, snap, ::launchCroppedPick)
            2 -> BattleResultStudioSection(vm)
            3 -> PetArtAndBattleFxSection(vm, ::launchCroppedPick)
            4 -> VoiceAndSignboardSection(vm)
            5 -> BattleSceneBgSection(vm, snap, ::launchCroppedPick)
            6 -> LobbyAndBgmSection(vm, snap, ::launchCroppedPick)
            7 -> UpdateRadarSection(vm)
            else -> AvatarDressupSection(
                engine = vm.avatarDressupEngine,
                onLog = { vm.appendLog(it) },
                onToast = { msg, _ -> vm.showSnack(msg) },
                initialSubTab = vm.pendingAvatarDressupSubTab,
                initialHighlightFlyId = vm.pendingAvatarFlyId,
            )
        }
    }
}

@Composable
private fun StylePreviewThumb(
    vm: StudioViewModel,
    kind: String,
    itemId: String,
    refreshKey: Int,
    modifier: Modifier,
) {
    var bmp by remember(kind, itemId, refreshKey) { mutableStateOf(vm.peekStylePreviewBitmap(kind, itemId)) }
    LaunchedEffect(kind, itemId, refreshKey) {
        if (bmp == null || bmp?.isRecycled == true) {
            bmp = withContext(Dispatchers.IO) { vm.modesEngine.getStylePreviewBitmap(kind, itemId) }
        }
    }
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(8.dp))
            .background(Color(0xFF0E172A))
            .border(1.dp, BorderBlue, RoundedCornerShape(8.dp)),
        contentAlignment = Alignment.Center,
    ) {
        val b = bmp
        if (b != null && !b.isRecycled) {
            Image(
                bitmap = b.asImageBitmap(),
                contentDescription = itemId,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
        } else {
            Icon(Icons.Default.Image, null, tint = TextSec.copy(alpha = 0.4f), modifier = Modifier.size(22.dp))
        }
    }
}

// =========================================================================
// Section 0: NameCards, Avatar Heads, Avatar Frames, 81 Emojis + Dynamic Spine
// =========================================================================
@Composable
private fun ProfileAndEmojiSection(
    vm: StudioViewModel,
    snap: ModesEngine.StyleStudioSnapshot,
    launchCrop: (String, Int, Int, (Bitmap) -> Unit) -> Unit,
) {
    var cat by remember { mutableStateOf("namecard") }
    var query by remember { mutableStateOf("") }
    var onlyMod by remember { mutableStateOf(false) }
    var bindTarget by remember { mutableStateOf<ModesEngine.ProfileUiItem?>(null) }

    val sourceList = remember(snap, cat) {
        when (cat) {
            "namecard" -> snap.namecards
            "avatar_head" -> snap.avatarHeads
            "avatar_frame" -> snap.avatarFrames
            else -> snap.emojis
        }
    }
    val filtered = remember(sourceList, query, onlyMod) {
        val q = query.trim().lowercase()
        sourceList.filter { it ->
            (!onlyMod || it.modified) &&
                (q.isEmpty() || it.name.lowercase().contains(q) || it.iconId.lowercase().contains(q) || it.desc.lowercase().contains(q))
        }
    }
    val modCnt = remember(sourceList) { sourceList.count { it.modified } }
    val refreshKey = vm.activeModes.size

    bindTarget?.let { target ->
        val options = remember(target.category) {
            StyleTables.OFFICIAL_DYNAMIC_SPINES.filter { it.category == target.category }
        }
        AlertDialog(
            onDismissRequest = { bindTarget = null },
            title = { Text("✨ 静态一键升动态", fontWeight = FontWeight.Bold, fontSize = 16.sp) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        "将「${target.name}」(#${target.iconId}) 升级为官方动态 Spine 演出（仅修补 profilephoto.bytes，毫秒生效、随时可还原）：",
                        fontSize = 12.5.sp,
                        color = TextSec,
                    )
                    options.forEach { opt ->
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = BgElev,
                            border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.5f)),
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    bindTarget = null
                                    vm.bindProfileDynamicSpine(target, opt)
                                },
                        ) {
                            Column(Modifier.padding(10.dp)) {
                                Text(opt.displayName, fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = AccentTeal)
                                Text(opt.desc, fontSize = 11.5.sp, color = TextSec)
                            }
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = {
                TextButton(onClick = { bindTarget = null }) { Text("取消") }
            },
        )
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val cats = listOf(
                            "namecard" to "名片 (${snap.namecards.size})",
                            "avatar_head" to "玩家头像 (${snap.avatarHeads.size})",
                            "avatar_frame" to "玩家头像框 (${snap.avatarFrames.size})",
                            "emoji" to "表情 (${snap.emojis.size})",
                        )
                        items(cats) { (id, lbl) ->
                            FilterChip(
                                selected = cat == id,
                                onClick = { cat = id; query = "" },
                                label = { Text(lbl, fontSize = 12.sp) },
                            )
                        }
                    }
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = query,
                            onValueChange = { query = it },
                            placeholder = { Text("搜名称或编号...", fontSize = 12.5.sp) },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        FilterChip(
                            selected = onlyMod,
                            onClick = { onlyMod = !onlyMod },
                            label = { Text("已改($modCnt)", fontSize = 11.5.sp) },
                        )
                    }
                    Text(
                        "✨ 点「升动态」可将任意普通款直接升级为双生烈阳 / 虹辉颂歌等官方动态 Spine；点「换图」可从相册手势裁剪替换。",
                        fontSize = 11.5.sp,
                        color = TextSec,
                    )
                    FilledTonalButton(
                        onClick = {
                            val bCat = when (cat) {
                                "emoji" -> com.minakami.seerskin.core.BatchImportEngine.CAT_EMOTICON
                                "avatar_frame" -> com.minakami.seerskin.core.BatchImportEngine.CAT_HEADFRAME
                                else -> com.minakami.seerskin.core.BatchImportEngine.CAT_PET_TYPE
                            }
                            vm.openBatchImport(bCat)
                        },
                        enabled = !vm.isBusy,
                        modifier = Modifier.fillMaxWidth().height(34.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                    ) {
                        Text("📂 按文件名批量替换散装图包（属性 / 表情 / 头像框 / 刻印）", fontSize = 11.5.sp)
                    }
                    if (cat == "avatar_head") {
                        Surface(
                            color = AccentTeal.copy(alpha = 0.12f),
                            shape = RoundedCornerShape(8.dp),
                            border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.4f)),
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    vm.selectedMainTab = 3
                                    vm.selectedWorkshopSubTab = 6
                                },
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 7.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    "💡 这里是「个人资料·玩家头像」；想单换精灵头像？",
                                    fontSize = 11.5.sp,
                                    color = TextPrimary,
                                    modifier = Modifier.weight(1f),
                                )
                                Text(
                                    "前往精灵头像 →",
                                    fontSize = 11.5.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = AccentTeal,
                                )
                            }
                        }
                    }
                }
            }
        }

        items(filtered.take(80), key = { "${it.category}:${it.iconId}" }) { item ->
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (item.modified) AccentTeal else BorderBlue),
                shape = RoundedCornerShape(12.dp),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    val isCard = item.category == "namecard"
                    StylePreviewThumb(
                        vm = vm,
                        kind = item.category,
                        itemId = item.iconId,
                        refreshKey = refreshKey,
                        modifier = if (isCard) Modifier.size(width = 86.dp, height = 48.dp) else Modifier.size(54.dp),
                    )
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(
                                item.name,
                                fontWeight = FontWeight.Bold,
                                fontSize = 13.5.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f, fill = false),
                            )
                            Text("#${item.iconId}", fontSize = 11.sp, color = TextSec)
                        }
                        if (item.boundDynamicSpine.isNotEmpty()) {
                            Text("✨ 已升动态：${item.boundDynamicSpine}", fontSize = 11.5.sp, color = AccentTeal, fontWeight = FontWeight.SemiBold)
                        } else if (item.origSpine.isNotEmpty()) {
                            Text("🌟 原生动态：${item.origSpine}", fontSize = 11.sp, color = AccentAmber)
                        } else if (item.desc.isNotEmpty()) {
                            Text(item.desc, fontSize = 11.sp, color = TextSec, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 4.dp)) {
                            // Classic 1_x emojis are not in profilephoto.bytes, so only show upgrade if numeric icon or non-emoji
                            val canUpgrade = item.category != "emoji" || item.iconId.all(Char::isDigit)
                            if (canUpgrade) {
                                FilledTonalButton(
                                    onClick = { bindTarget = item },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                    modifier = Modifier.height(30.dp),
                                ) {
                                    Text("✨ 升动态", fontSize = 11.5.sp)
                                }
                            }
                            OutlinedButton(
                                onClick = {
                                    val (tw, th) = if (isCard) 1488 to 808 else 256 to 256
                                    launchCrop("裁剪替换 · ${item.name}", tw, th) { bmp ->
                                        vm.replaceProfileItemImage(item, bmp)
                                    }
                                },
                                enabled = !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                modifier = Modifier.height(30.dp),
                            ) {
                                Text("📷 换图", fontSize = 11.5.sp)
                            }
                            if (item.boundDynamicSpine.isNotEmpty()) {
                                TextButton(
                                    onClick = { vm.restoreStyleRecord("style_dyn::${item.category}::${item.iconId}") },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                                    modifier = Modifier.height(30.dp),
                                ) {
                                    Text("还原动态", fontSize = 11.sp, color = Color(0xFFF87171))
                                }
                            } else if (item.imgModified) {
                                TextButton(
                                    onClick = { vm.restoreStyleRecord("style_img::${item.category}::${item.iconId}") },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                                    modifier = Modifier.height(30.dp),
                                ) {
                                    Text("还原图", fontSize = 11.sp, color = Color(0xFFF87171))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// =========================================================================
// Section 1: Mintmark Icon & Rarity Studio (3,848+ Mintmarks: Custom Icon, Official Swap, 6-Tier Rarity & 7 Frames)
// =========================================================================
@Composable
private fun MintmarkRaritySection(
    vm: StudioViewModel,
    snap: ModesEngine.StyleStudioSnapshot,
    launchCrop: (String, Int, Int, (Bitmap) -> Unit) -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var filterRarity by remember { mutableIntStateOf(-1) } // -1=all, -2=modified, 0..6=specific
    var pickTarget by remember { mutableStateOf<ModesEngine.MintmarkUiItem?>(null) }
    var swapTarget by remember { mutableStateOf<ModesEngine.MintmarkUiItem?>(null) }
    var swapSearch by remember { mutableStateOf("") }
    var syncSameName by remember { mutableStateOf(true) }
    var showFramesPanel by remember { mutableStateOf(false) }
    val refreshKey = vm.activeModes.size

    val filtered = remember(snap.mintmarks, query, filterRarity) {
        val q = query.trim().lowercase()
        snap.mintmarks.filter { m ->
            val rOk = when (filterRarity) {
                -1 -> true
                -2 -> m.modified
                else -> m.rarity == filterRarity
            }
            rOk && (q.isEmpty() || m.name.lowercase().contains(q) || m.id.toString().contains(q))
        }
    }
    val modCount = remember(snap.mintmarks) { snap.mintmarks.count { it.modified } }
    val modFrameSet = remember(vm.activeModes) {
        vm.activeModes
            .filter { it.kind == "style_atlas_img" && it.id.startsWith("style_img::mintmark_frame::") }
            .map { it.targetKey }
            .toSet()
    }

    pickTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { pickTarget = null },
            title = { Text("🔮 修改刻印品质 · ${target.name}", fontWeight = FontWeight.Bold, fontSize = 15.sp) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (target.sameNameIds.size > 1) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(8.dp))
                                .background(Color(0x1E14B8A6))
                                .clickable { syncSameName = !syncSameName }
                                .padding(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            Checkbox(checked = syncSameName, onCheckedChange = { syncSameName = it })
                            Text(
                                "自动同步同名共 ${target.sameNameIds.size} 个 ID（推荐，防改错序号）",
                                fontSize = 12.sp,
                                color = AccentTeal,
                            )
                        }
                    }
                    StyleTables.RARITY_TIERS.filter { it.value in 1..6 }.forEach { tier ->
                        val isCur = tier.value == target.rarity
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = if (isCur) Color(tier.colorArgb).copy(alpha = 0.22f) else BgElev,
                            border = BorderStroke(1.dp, Color(tier.colorArgb).copy(alpha = if (isCur) 0.9f else 0.45f)),
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    pickTarget = null
                                    vm.setMintmarkRarity(target, tier.value, syncSameName)
                                },
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 9.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                Box(
                                    modifier = Modifier
                                        .size(14.dp)
                                        .clip(CircleShape)
                                        .background(Color(tier.colorArgb)),
                                )
                                Text(tier.label, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                                if (isCur) Text("当前", fontSize = 11.sp, color = Color(tier.colorArgb))
                            }
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = {
                TextButton(onClick = { pickTarget = null }) { Text("取消") }
            },
        )
    }

    swapTarget?.let { target ->
        val candidates = remember(snap.mintmarks, swapSearch) {
            val q = swapSearch.trim().lowercase()
            snap.mintmarks.filter {
                it.iconBundle.isNotEmpty() &&
                    (q.isEmpty() || it.name.lowercase().contains(q) || it.id.toString().contains(q))
            }.take(30)
        }
        AlertDialog(
            onDismissRequest = { swapTarget = null },
            title = { Text("🔄 官方刻印贴图互换 · ${target.name}", fontWeight = FontWeight.Bold, fontSize = 14.5.sp) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = swapSearch,
                        onValueChange = { swapSearch = it },
                        placeholder = { Text("搜想要套用的源刻印名或 ID...", fontSize = 12.sp) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    LazyColumn(
                        modifier = Modifier.heightIn(max = 280.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        items(candidates, key = { it.id }) { src ->
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = BgElev,
                                border = BorderStroke(1.dp, BorderBlue),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clickable {
                                        swapTarget = null
                                        vm.swapMintmarkIconOfficial(target, src, syncSameName)
                                    },
                            ) {
                                Row(
                                    modifier = Modifier.padding(8.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    StylePreviewThumb(
                                        vm = vm,
                                        kind = "mintmark",
                                        itemId = src.id.toString(),
                                        refreshKey = refreshKey,
                                        modifier = Modifier.size(36.dp),
                                    )
                                    Column(Modifier.weight(1f)) {
                                        Text(src.name, fontWeight = FontWeight.SemiBold, fontSize = 12.5.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                        Text("#${src.id} · ${src.typeLabel}", fontSize = 11.sp, color = TextSec)
                                    }
                                    Text("选它", fontSize = 11.5.sp, color = AccentTeal, fontWeight = FontWeight.Bold)
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { swapTarget = null }) { Text("取消") } },
        )
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("🔮 全游戏 ${snap.mintmarks.size} 枚刻印 · 改贴图 / 改品质", fontWeight = FontWeight.Bold, fontSize = 14.sp)
                        FilterChip(
                            selected = showFramesPanel,
                            onClick = { showFramesPanel = !showFramesPanel },
                            label = { Text("🎨 品质底框", fontSize = 11.5.sp) },
                        )
                    }
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { syncSameName = !syncSameName },
                    ) {
                        Checkbox(checked = syncSameName, onCheckedChange = { syncSameName = it })
                        Text("同名多 ID 刻印自动同步修改（推荐，防止改错序号）", fontSize = 12.sp, color = AccentTeal)
                    }
                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        placeholder = { Text("搜刻印名称或 ID（如 航行6000天 / 星璨·梦响）...", fontSize = 12.5.sp) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val filters = listOf(
                            -1 to "全部",
                            -2 to "已改($modCount)",
                            5 to "金·传说",
                            4 to "紫·史诗",
                            3 to "蓝·稀有",
                            2 to "绿·精良",
                            1 to "灰·普通",
                            6 to "红·隐藏",
                        )
                        items(filters) { (v, lbl) ->
                            FilterChip(
                                selected = filterRarity == v,
                                onClick = { filterRarity = v },
                                label = { Text(lbl, fontSize = 11.5.sp) },
                            )
                        }
                    }
                }
            }
        }

        if (showFramesPanel) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, AccentAmber.copy(alpha = 0.6f)),
                    shape = RoundedCornerShape(14.dp),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("🎨 7 档品质底框贴图自定义（art_ui_common）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = AccentAmber)
                        StyleTables.QUALITY_FRAMES.forEach { spec ->
                            val fMod = spec.sprite in modFrameSet
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                StylePreviewThumb(
                                    vm = vm,
                                    kind = "mintmark_frame",
                                    itemId = spec.sprite,
                                    refreshKey = refreshKey,
                                    modifier = Modifier.size(40.dp),
                                )
                                Column(Modifier.weight(1f)) {
                                    Text(spec.label, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = Color(spec.colorArgb))
                                    Text(if (fMod) "${spec.sprite} · 已自定义" else spec.sprite, fontSize = 11.sp, color = if (fMod) AccentTeal else TextSec)
                                }
                                FilledTonalButton(
                                    onClick = {
                                        launchCrop("裁剪底框 · ${spec.label}", 128, 128) { bmp ->
                                            vm.replaceMintmarkQualityFrame(spec, bmp)
                                        }
                                    },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                    modifier = Modifier.height(30.dp),
                                ) { Text("📷 换底框", fontSize = 11.5.sp) }
                                if (fMod) {
                                    TextButton(
                                        onClick = { vm.restoreStyleRecord("style_img::mintmark_frame::${spec.sprite}") },
                                        enabled = !vm.isBusy,
                                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                                        modifier = Modifier.height(30.dp),
                                    ) { Text("还原", fontSize = 11.sp, color = Color(0xFFF87171)) }
                                }
                            }
                        }
                    }
                }
            }
        }

        items(filtered.take(80), key = { it.id }) { m ->
            val tier = StyleTables.RARITY_BY_VALUE[m.rarity]
            val tColor = Color(tier?.colorArgb ?: 0xFF64748BL)
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (m.modified) AccentTeal else tColor.copy(alpha = 0.5f)),
                shape = RoundedCornerShape(12.dp),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Box(
                        modifier = Modifier
                            .size(52.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .border(2.dp, tColor, RoundedCornerShape(10.dp)),
                    ) {
                        StylePreviewThumb(
                            vm = vm,
                            kind = "mintmark",
                            itemId = m.id.toString(),
                            refreshKey = refreshKey,
                            modifier = Modifier.fillMaxSize(),
                        )
                    }
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(
                                m.name,
                                fontWeight = FontWeight.Bold,
                                fontSize = 13.5.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f, fill = false),
                            )
                            Text("#${m.id}", fontSize = 11.sp, color = TextSec)
                            if (m.sameNameIds.size > 1) {
                                Text("×${m.sameNameIds.size}", fontSize = 10.5.sp, color = AccentAmber)
                            }
                        }
                        Text(
                            "${m.typeLabel} · ${tier?.shortLabel ?: "${m.rarity}档"}" +
                                (if (m.rarityModified) " · 已改品质" else "") +
                                (if (m.iconModified) " · 已改贴图" else ""),
                            fontSize = 11.5.sp,
                            color = if (m.modified) AccentTeal else TextSec,
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 2.dp)) {
                            FilledTonalButton(
                                onClick = { pickTarget = m },
                                enabled = !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 9.dp, vertical = 2.dp),
                                modifier = Modifier.height(29.dp),
                            ) {
                                Text("改品质", fontSize = 11.sp)
                            }
                            if (m.iconBundle.isNotEmpty()) {
                                OutlinedButton(
                                    onClick = {
                                        launchCrop("裁剪刻印贴图 · ${m.name}", 128, 128) { bmp ->
                                            vm.replaceMintmarkIcon(m, syncSameName, bmp)
                                        }
                                    },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 9.dp, vertical = 2.dp),
                                    modifier = Modifier.height(29.dp),
                                ) {
                                    Text("📷 换贴图", fontSize = 11.sp)
                                }
                                OutlinedButton(
                                    onClick = { swapSearch = ""; swapTarget = m },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 9.dp, vertical = 2.dp),
                                    modifier = Modifier.height(29.dp),
                                ) {
                                    Text("🔄 互换", fontSize = 11.sp)
                                }
                            }
                            if (m.iconModified) {
                                TextButton(
                                    onClick = { vm.restoreStyleRecord("style_img::mintmark_icon::${m.id}") },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 5.dp, vertical = 2.dp),
                                    modifier = Modifier.height(29.dp),
                                ) {
                                    Text("还原图", fontSize = 11.sp, color = Color(0xFFF87171))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// =========================================================================
// Section 2: Real In-Game Battle Arena Background (Scene_SC_PVE 2D Wallpaper)
// =========================================================================
@Composable
private fun BattleSceneBgSection(
    vm: StudioViewModel,
    snap: ModesEngine.StyleStudioSnapshot,
    launchCrop: (String, Int, Int, (Bitmap) -> Unit) -> Unit,
) {
    val isMod = snap.battleSceneDetail.isNotEmpty()
    val refreshKey = vm.activeModes.size

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (isMod) AccentTeal else BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("🏟️ 实机对战擂台背景", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                        Surface(
                            shape = RoundedCornerShape(99.dp),
                            color = if (isMod) AccentTeal.copy(alpha = 0.2f) else BgElev,
                        ) {
                            Text(
                                text = if (isMod) "已生效 · 2D壁纸" else "默认 3D 擂台",
                                fontSize = 11.sp,
                                color = if (isMod) AccentTeal else TextSec,
                                modifier = Modifier.padding(horizontal = 9.dp, vertical = 3.dp),
                            )
                        }
                    }
                    Text(
                        "直接修改 Unity 战斗场景 Scene_SC_PVE 的 Layer-9 背景层，隐藏 3D 立柱并关闭场景雾效，精灵、技能特效与战斗 UI 完整浮在你的 1920×1080 壁纸前方，随时一键无损还原官方 3D 星空擂台！",
                        fontSize = 12.sp,
                        color = TextSec,
                        lineHeight = 17.sp,
                    )
                    StylePreviewThumb(
                        vm = vm,
                        kind = "battle_scene",
                        itemId = "beijing_02",
                        refreshKey = refreshKey,
                        modifier = Modifier
                            .fillMaxWidth()
                            .aspectRatio(16f / 9f),
                    )
                    if (isMod) {
                        Text("当前状态：${snap.battleSceneDetail}", fontSize = 12.sp, color = AccentTeal)
                    }
                    Button(
                        onClick = {
                            launchCrop("裁剪实机对战背景 (16:9)", 1920, 1080) { bmp ->
                                vm.replaceBattleSceneBg(bmp, "相册自定义壁纸")
                            }
                        },
                        enabled = !vm.isBusy,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Icon(Icons.Default.Image, null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("📷 从相册选图替换实机对战背景")
                    }
                    if (isMod) {
                        OutlinedButton(
                            onClick = { vm.restoreStyleRecord("style_battle_scene") },
                            enabled = !vm.isBusy,
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = Color(0xFFF87171)),
                            border = BorderStroke(1.dp, Color(0xFFF87171).copy(alpha = 0.6f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text("↩️ 一键还原官方默认 3D 星空擂台")
                        }
                    }
                }
            }
        }
    }
}

// =========================================================================
// Section 3: Lobby 3 Dynamic Backgrounds & Game BGM Studio
// =========================================================================
@Composable
private fun LobbyAndBgmSection(
    vm: StudioViewModel,
    snap: ModesEngine.StyleStudioSnapshot,
    launchCrop: (String, Int, Int, (Bitmap) -> Unit) -> Unit,
) {
    var bgmQuery by remember { mutableStateOf("") }
    var pendingBgmTarget by remember { mutableStateOf<ModesEngine.LobbyBgmUiItem?>(null) }
    var pendingVideoTarget by remember { mutableStateOf<Pair<String, String>?>(null) }
    var swapTargetSlot by remember { mutableStateOf<StyleTables.LobbyBgSlot?>(null) }
    var syncSwapBgm by remember { mutableStateOf(true) }
    val refreshKey = vm.activeModes.size

    val audioPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val tgt = pendingBgmTarget
        pendingBgmTarget = null
        if (uri != null && tgt != null) {
            vm.replaceGameBgm(tgt.bundleName, tgt.title, uri)
        }
    }

    val videoPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val tgt = pendingVideoTarget
        pendingVideoTarget = null
        if (uri != null && tgt != null) {
            vm.replaceGameVideo(tgt.first, tgt.second, uri)
        }
    }

    swapTargetSlot?.let { tSl ->
        val others = remember(tSl.id) { StyleTables.LOBBY_BG_SLOTS.filter { it.id != tSl.id } }
        AlertDialog(
            onDismissRequest = { swapTargetSlot = null },
            title = { Text("✨ 切换官方动态主页背景", fontWeight = FontWeight.Bold, fontSize = 15.sp) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("将「${tSl.name}」替换为以下任意一套官方动态主页背景：", fontSize = 12.sp, color = TextSec)
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { syncSwapBgm = !syncSwapBgm },
                    ) {
                        Checkbox(checked = syncSwapBgm, onCheckedChange = { syncSwapBgm = it })
                        Text("同步切换专属主页 BGM（推荐）", fontSize = 12.5.sp)
                    }
                    others.forEach { sSl ->
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = BgElev,
                            border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.5f)),
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    swapTargetSlot = null
                                    vm.swapLobbyBgOfficial(tSl.id, sSl.id, syncSwapBgm)
                                },
                        ) {
                            Column(Modifier.padding(10.dp)) {
                                Text(sSl.name, fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = AccentTeal)
                                Text(sSl.desc, fontSize = 11.5.sp, color = TextSec)
                            }
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { swapTargetSlot = null }) { Text("取消") } },
        )
    }

    val filteredBgms = remember(snap.bgms, bgmQuery) {
        val q = bgmQuery.trim().lowercase()
        if (q.isEmpty()) snap.bgms.take(40)
        else snap.bgms.filter { it.title.lowercase().contains(q) || it.bundleName.lowercase().contains(q) || it.scene.lowercase().contains(q) }.take(60)
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Text("🌌 主页 3 套动态背景（默认 / 悦动星辰 / 古堡晚宴）", fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
        }

        items(snap.lobbyBgs, key = { it.first.id }) { (slot, activeDetail) ->
            val isMod = activeDetail.isNotEmpty()
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (isMod) AccentTeal else BorderBlue),
                shape = RoundedCornerShape(12.dp),
            ) {
                Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        StylePreviewThumb(
                            vm = vm,
                            kind = "lobby_bg",
                            itemId = slot.id,
                            refreshKey = refreshKey,
                            modifier = Modifier.size(width = 88.dp, height = 46.dp),
                        )
                        Column(Modifier.weight(1f)) {
                            Text(slot.name, fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                            Text(if (isMod) activeDetail else slot.desc, fontSize = 11.5.sp, color = if (isMod) AccentTeal else TextSec)
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        FilledTonalButton(
                            onClick = {
                                launchCrop("裁剪主页壁纸 · ${slot.name}", 1724, 798) { bmp ->
                                    vm.replaceLobbyBgWallpaper(slot.id, bmp)
                                }
                            },
                            enabled = !vm.isBusy,
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                            modifier = Modifier.weight(1f).height(32.dp),
                        ) {
                            Text("📷 换高清壁纸", fontSize = 11.5.sp)
                        }
                        OutlinedButton(
                            onClick = { swapTargetSlot = slot },
                            enabled = !vm.isBusy,
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                            modifier = Modifier.weight(1f).height(32.dp),
                        ) {
                            Text("✨ 换官方背景", fontSize = 11.5.sp)
                        }
                        if (isMod) {
                            TextButton(
                                onClick = { vm.restoreStyleRecord("style_lobby::${slot.id}") },
                                enabled = !vm.isBusy,
                                contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                                modifier = Modifier.height(32.dp),
                            ) {
                                Text("还原", fontSize = 11.5.sp, color = Color(0xFFF87171))
                            }
                        }
                    }
                }
            }
        }

        item {
            Spacer(Modifier.height(4.dp))
            Text("🎬 登录封面 / 巅峰动态视频 & ⚡ 起飞极速跳过", fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
        }

        item {
            val activeVideoMap = remember(vm.activeModes) {
                vm.activeModes.filter { it.kind == "style_video" }.associateBy { it.targetKey }
            }
            val videoSlots = listOf(
                Triple("game_videos_welcome_loop", "🌊 周更登录页动态封面", "替换登录界面的循环背景视频（支持任意 H.264 MP4）"),
                Triple("game_videos_dianfeng", "🏆 巅峰首页神光动态视频", "替换巅峰圣战主界面循环播放的动态视频"),
                Triple("game_videos_login_loop_2", "🚀 登录飞船起飞+跃迁三段过场", "一键 10x 极速跳过飞船冲出蓝星起飞(Loop_2) + 白光(Loop_4) + 进大厅(Loop_5)，约 7 秒压至 0.7 秒"),
            )
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                for ((bn, title, desc) in videoSlots) {
                    val rec = activeVideoMap[bn]
                    val isMod = rec != null
                    val isLive = rec == null || vm.modeLiveStatusMap[rec.id] != false
                    val isOverwritten = isMod && !isLive
                    Card(
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(
                            1.dp,
                            when {
                                isOverwritten -> Color(0xFFF59E0B)
                                isMod -> AccentTeal
                                else -> BorderBlue
                            },
                        ),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(title, fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                            Text(
                                when {
                                    isOverwritten -> "⚠️ 已被官服周更覆盖（当前游戏为官版）· 原设：${rec!!.detail}"
                                    isMod -> "🟢 已生效：${rec!!.detail}"
                                    else -> desc
                                },
                                fontSize = 11.5.sp,
                                color = when {
                                    isOverwritten -> Color(0xFFFBBF24)
                                    isMod -> AccentTeal
                                    else -> TextSec
                                },
                            )
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                if (isOverwritten) {
                                    Button(
                                        onClick = { vm.reloadModeRecord(rec!!.id) },
                                        enabled = !vm.isBusy,
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                        modifier = Modifier.weight(1f).height(32.dp),
                                    ) { Text("🔄 重新生效", fontSize = 11.5.sp) }
                                } else if (bn == "game_videos_login_loop_2") {
                                    Button(
                                        onClick = { vm.applyTakeoffFastSkip() },
                                        enabled = !vm.isBusy,
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                        modifier = Modifier.weight(1f).height(32.dp),
                                    ) { Text("⚡ 10x 极速跳过", fontSize = 11.5.sp) }
                                }
                                FilledTonalButton(
                                    onClick = {
                                        pendingVideoTarget = bn to title
                                        videoPicker.launch(arrayOf("video/mp4", "video/*"))
                                    },
                                    enabled = !vm.isBusy,
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                    modifier = Modifier.weight(1f).height(32.dp),
                                ) { Text("🎬 选 MP4 替换", fontSize = 11.5.sp) }
                                if (isMod) {
                                    TextButton(
                                        onClick = { vm.restoreStyleRecord("style_video::$bn") },
                                        enabled = !vm.isBusy,
                                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                                        modifier = Modifier.height(32.dp),
                                    ) { Text(if (isOverwritten) "清除记录" else "还原", fontSize = 11.5.sp, color = Color(0xFFF87171)) }
                                }
                            }
                        }
                    }
                }
            }
        }

        item {
            Spacer(Modifier.height(4.dp))
            Text("🎵 游戏 BGM 音乐替换（共 ${snap.bgms.size} 首 · 支持 MP3/M4A/WAV/FLAC）", fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
            Spacer(Modifier.height(6.dp))
            OutlinedTextField(
                value = bgmQuery,
                onValueChange = { bgmQuery = it },
                placeholder = { Text("搜 BGM（如 MSS_BGM / 悦动星辰 / login / fight）...", fontSize = 12.5.sp) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
        }

        items(filteredBgms, key = { it.bundleName }) { bgm ->
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (bgm.modified) AccentTeal else BorderBlue),
                shape = RoundedCornerShape(11.dp),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 9.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(bgm.title, fontWeight = FontWeight.SemiBold, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(
                            "${bgm.scene} · ${bgm.bundleName}" + if (bgm.modified) " · 已替换" else "",
                            fontSize = 11.sp,
                            color = if (bgm.modified) AccentTeal else TextSec,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    FilledTonalButton(
                        onClick = {
                            pendingBgmTarget = bgm
                            audioPicker.launch(arrayOf("audio/*"))
                        },
                        enabled = !vm.isBusy,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                        modifier = Modifier.height(30.dp),
                    ) {
                        Text("🎵 换歌", fontSize = 11.5.sp)
                    }
                    if (bgm.modified) {
                        TextButton(
                            onClick = { vm.restoreStyleRecord("style_bgm::${bgm.bundleName}") },
                            enabled = !vm.isBusy,
                            contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                            modifier = Modifier.height(30.dp),
                        ) {
                            Text("还原", fontSize = 11.sp, color = Color(0xFFF87171))
                        }
                    }
                }
            }
        }
    }
}

// =========================================================================
// Section 7: Weekly Update Radar (周更透视镜)
// =========================================================================
@Composable
private fun UpdateRadarSection(vm: StudioViewModel) {
    LaunchedEffect(Unit) {
        if (vm.radarOverview == null) vm.loadUpdateRadar()
    }
    var selectedPkg by remember { mutableStateOf("PetAnimPackage") }
    val ov = vm.radarOverview
    val diff = vm.radarDiff

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("🔭 周更透视镜（100% 只读快照）", fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
                        FilledTonalButton(
                            onClick = { vm.loadUpdateRadar(forceCapture = true) },
                            enabled = !vm.radarLoading,
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                            modifier = Modifier.height(30.dp),
                        ) {
                            Text(if (vm.radarLoading) "扫描中..." else "📸 留存快照", fontSize = 11.5.sp)
                        }
                    }
                    if (ov != null) {
                        Text(
                            "精灵包 ${ov.petVersion.ifEmpty { "-" }} · 主资源 ${ov.defVersion.ifEmpty { "-" }} · 配置表 ${ov.cfgVersion.ifEmpty { "-" }}",
                            fontSize = 11.sp,
                            color = TextSec,
                        )
                    }
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        items(com.minakami.seerskin.core.UpdateRadarEngine.RADAR_PKGS) { pkg ->
                            val cnt = ov?.snapshotsByPkg?.get(pkg)?.size ?: 0
                            FilterChip(
                                selected = selectedPkg == pkg,
                                onClick = { selectedPkg = pkg },
                                label = { Text("$pkg ($cnt)", fontSize = 11.5.sp) },
                            )
                        }
                    }
                    val snaps = ov?.snapshotsByPkg?.get(selectedPkg).orEmpty()
                    if (snaps.size >= 2) {
                        Button(
                            onClick = { vm.runRadarDiff(selectedPkg, snaps[1].version, snaps[0].version) },
                            enabled = !vm.radarLoading,
                            modifier = Modifier.fillMaxWidth().height(36.dp),
                        ) {
                            Text("🔍 一键对比最新两版（${snaps[1].version.take(8)} → ${snaps[0].version.take(8)}）", fontSize = 12.sp)
                        }
                    } else {
                        Text(
                            "💡 已自动存档当前官方清单快照！等下次游戏周更后再点这里，即可 1 秒透视新增精灵、皮肤、立绘与活动素材。",
                            fontSize = 11.5.sp,
                            color = AccentTeal,
                        )
                    }
                    FilledTonalButton(
                        onClick = { vm.generateAndShareWeeklyPoster() },
                        enabled = !vm.posterGenerating && !vm.radarLoading,
                        modifier = Modifier.fillMaxWidth().height(36.dp),
                    ) {
                        Text(
                            if (vm.posterGenerating) "⏳ 正在渲染 1080px 杂志风长图..." else "📰 一键生成 1080px 周更图鉴日报长图并分享",
                            fontSize = 12.sp,
                        )
                    }
                }
            }
        }

        if (diff != null && diff.pkg == selectedPkg) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, AccentTeal),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(
                            "📊 ${diff.pkg} 差分：+${diff.addedBundleCount} 新增包 · ~${diff.changedBundleCount} 更新包 · +${diff.addedAssetCount} 新资源",
                            fontWeight = FontWeight.Bold,
                            fontSize = 13.sp,
                            color = AccentTeal,
                        )
                        if (diff.newPets.isNotEmpty()) {
                            Text("🧬 本次新增精灵/皮肤模型 (${diff.newPets.size})：", fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
                            diff.newPets.take(30).forEach { np ->
                                Text(
                                    "• #${np.pid} ${np.name} (${if (np.isSpine) "Spine" else "FT"} · ${np.sizeBytes / 1024} KB)",
                                    fontSize = 11.5.sp,
                                    color = TextPrimary,
                                )
                            }
                        }
                        diff.categories.take(8).forEach { cat ->
                            Text("${cat.label} (+${cat.items.size})", fontWeight = FontWeight.SemiBold, fontSize = 12.sp, color = TextPrimary)
                            Text(
                                cat.items.take(10).joinToString("、") + if (cat.items.size > 10) " 等…" else "",
                                fontSize = 11.sp,
                                color = TextSec,
                            )
                        }
                    }
                }
            }
        }

        if (ov != null && ov.newestPets.isNotEmpty()) {
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("🆕 当前客户端最新收录精灵与皮肤（Top 20）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                        ov.newestPets.forEach { (pid, name) ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Text("#$pid  $name", fontSize = 12.sp, color = TextPrimary)
                                Text(
                                    if ((pid.toLongOrNull() ?: 0L) >= 1_400_000L) "皮肤" else "精灵",
                                    fontSize = 11.sp,
                                    color = AccentTeal,
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}
