package com.minakami.seerskin.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Bitmap
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.minakami.seerskin.core.ModesEngine
import com.minakami.seerskin.core.ModesTables
import kotlin.random.Random

/**
 * 🍡 苏摩小屋 Tab（Android v1.4.0）
 * 3 子页：
 *  0) 团子换肤 & 立绘 & 表情包（73 独立团子 + 68 大作战立绘 + 透明 GIF/PNG 存相册）
 *  1) 🧩 捏团子 DIY & 表情包（68 只总骨架 9 部件自由混血 / 亲代遗传 / 盲盒 / 分享码 / 一键写游戏 & 透明 GIF）
 *  2) 💬 随机台词编辑器（dangoAction 冒泡台词 + dangoStory 故事文案）
 */
@Composable
fun SumoTabScreen(vm: StudioViewModel) {
    val subTab = vm.selectedSumoSubTab

    LaunchedEffect(vm.gameValid, subTab) {
        if (!vm.gameValid) return@LaunchedEffect
        when (subTab) {
            0 -> vm.ensureSumoCatalogLoaded()
            1 -> vm.ensureMasterSomuaLoaded()
            2 -> vm.ensureSumoDialoguesLoaded()
        }
    }

    Column(Modifier.fillMaxSize()) {
        ScrollableTabRow(
            selectedTabIndex = subTab,
            containerColor = BgElev,
            contentColor = AccentBlue,
            edgePadding = 8.dp,
        ) {
            listOf("🍡 团子换肤 & 表情包", "🧩 9部件捏团子DIY", "💬 随机台词").forEachIndexed { i, title ->
                Tab(
                    selected = subTab == i,
                    onClick = { vm.selectedSumoSubTab = i },
                    text = { Text(title, fontSize = 12.5.sp, maxLines = 1) },
                )
            }
        }

        if (!vm.gameValid) {
            Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
                Text("请先在「管理 → 权限设置」完成游戏目录授权后再浏览苏摩小屋。", color = TextSec, fontSize = 13.sp)
            }
            return
        }

        when (subTab) {
            0 -> SumoTuanziSubTab(vm)
            1 -> SumoMasterDiySubTab(vm)
            2 -> SumoDialoguesSubTab(vm)
        }
    }
}

@Composable
fun ModeThumbBox(
    vm: StudioViewModel,
    kind: String,
    itemId: String,
    sizeDp: Int = 56,
    allowCdnPull: Boolean = false,
) {
    var bmp by remember(kind, itemId) { mutableStateOf(vm.peekModePreviewBitmap(kind, itemId)) }
    LaunchedEffect(kind, itemId) {
        if (bmp == null || bmp?.isRecycled == true) {
            bmp = vm.loadModePreviewBitmap(kind, itemId, allowCdnPull = allowCdnPull)
        }
    }
    Box(
        modifier = Modifier
            .size(sizeDp.dp)
            .clip(RoundedCornerShape(10.dp))
            .background(Color(0xFF0A1020)),
        contentAlignment = Alignment.Center,
    ) {
        if (bmp != null) {
            Image(
                bitmap = bmp!!.asImageBitmap(),
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
        } else {
            Icon(Icons.Default.AutoAwesome, null, tint = Color(0xFF475569), modifier = Modifier.size(22.dp))
        }
    }
}

@Composable
private fun SumoTuanziSubTab(vm: StudioViewModel) {
    var search by remember { mutableStateOf("") }
    var stageFilter by remember { mutableStateOf("all") }
    var targetItem by remember { mutableStateOf<ModesEngine.SumoCatalogItem?>(null) }
    var sourceItem by remember { mutableStateOf<ModesEngine.SumoCatalogItem?>(null) }
    var syncPortrait by remember { mutableStateOf(true) }
    var portraitPickTarget by remember { mutableStateOf<ModesEngine.SumoCatalogItem?>(null) }

    val portraitPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        val tgt = portraitPickTarget
        portraitPickTarget = null
        if (uri != null && tgt != null) {
            vm.injectSumoPortraitUri(tgt, uri)
        }
    }

    val filtered = remember(vm.sumoCatalog, search, stageFilter) {
        val q = search.trim().lowercase()
        vm.sumoCatalog.filter { it ->
            val okStage = stageFilter == "all" || it.stage == stageFilter
            val okQ = q.isEmpty() || it.name.lowercase().contains(q) || it.key.lowercase().contains(q) || it.tag.lowercase().contains(q)
            okStage && okQ
        }
    }

    Column(Modifier.fillMaxSize()) {
        // Swap Dock
        Surface(color = BgCard, tonalElevation = 4.dp) {
            Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Surface(
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(10.dp),
                        color = BgDeep,
                        border = BorderStroke(1.dp, if (targetItem != null) AccentBlue else BorderBlue),
                    ) {
                        Column(Modifier.padding(8.dp)) {
                            Text("被替换目标", fontSize = 10.sp, color = TextSec)
                            Text(targetItem?.name ?: "点下方「设为目标」", fontSize = 12.5.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    Icon(Icons.Default.ArrowForward, null, tint = AccentBlue, modifier = Modifier.size(18.dp))
                    Surface(
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(10.dp),
                        color = BgDeep,
                        border = BorderStroke(1.dp, if (sourceItem != null) AccentTeal else BorderBlue),
                    ) {
                        Column(Modifier.padding(8.dp)) {
                            Text("换成这个苏摩", fontSize = 10.sp, color = TextSec)
                            Text(sourceItem?.name ?: "点下方「设为外观」", fontSize = 12.5.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clickable { syncPortrait = !syncPortrait }) {
                        Checkbox(checked = syncPortrait, onCheckedChange = { syncPortrait = it })
                        Text("同步大作战立绘", fontSize = 12.sp, color = TextSec)
                    }
                    Button(
                        enabled = targetItem != null && sourceItem != null && targetItem!!.hasSpine && sourceItem!!.hasSpine && !vm.isBusy,
                        onClick = { vm.swapSumoTuanzi(targetItem!!, sourceItem!!, syncPortrait) },
                    ) {
                        Text("✨ 一键替换团子", fontSize = 12.sp)
                    }
                }
            }
        }

        // Search & stage chips
        Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            OutlinedTextField(
                value = search,
                onValueChange = { search = it },
                modifier = Modifier.fillMaxWidth(),
                singleLine = true,
                placeholder = { Text("搜索苏摩名 / 编号（共 ${vm.sumoCatalog.size} 项）", fontSize = 12.5.sp) },
                leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
            )
            LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                val stages = listOf("all" to "全部", "adult" to "成年团子", "sp" to "特殊", "teen" to "成长", "baby" to "幼年", "portrait_only" to "大作战专属")
                items(stages) { (k, lbl) ->
                    FilterChip(
                        selected = stageFilter == k,
                        onClick = { stageFilter = k },
                        label = { Text(lbl, fontSize = 11.5.sp) },
                    )
                }
            }
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(filtered, key = { it.key }) { item ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            ModeThumbBox(vm, item.previewKind, item.previewId, sizeDp = 52, allowCdnPull = false)
                            Column(Modifier.weight(1f)) {
                                Text(item.name, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = TextPrimary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Text(item.stageLabel, fontSize = 11.sp, color = AccentBlue)
                                    if (item.hasSpine) {
                                        Text(if (item.spineCached) "已缓存" else "云端按需", fontSize = 10.5.sp, color = if (item.spineCached) AccentEmerald else AccentAmber)
                                    }
                                    if (item.hasPortrait) Text("含立绘", fontSize = 10.5.sp, color = AccentPurple)
                                }
                            }
                            if (item.hasSpine) {
                                FilledTonalButton(
                                    onClick = { vm.openTuanziStickerPreview(item.key, item.name) },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                                ) {
                                    Text("🎞️ 预览/GIF", fontSize = 11.5.sp)
                                }
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            if (item.hasSpine) {
                                OutlinedButton(
                                    modifier = Modifier.weight(1f),
                                    onClick = { targetItem = item },
                                    contentPadding = PaddingValues(vertical = 4.dp),
                                ) { Text("设为目标", fontSize = 11.5.sp) }
                                Button(
                                    modifier = Modifier.weight(1f),
                                    onClick = { sourceItem = item },
                                    contentPadding = PaddingValues(vertical = 4.dp),
                                ) { Text("设为外观", fontSize = 11.5.sp) }
                            }
                            if (item.hasPortrait) {
                                FilledTonalButton(
                                    onClick = {
                                        portraitPickTarget = item
                                        portraitPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                                    },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                ) { Text("🖼️ 换立绘", fontSize = 11.5.sp) }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SumoMasterDiySubTab(vm: StudioViewModel) {
    val ctx = LocalContext.current
    val meta = vm.masterSomuaMeta
    if (meta == null) {
        Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("需要载入苏摩 68 只总骨架包 (somuamodel)", color = TextSec, fontSize = 13.sp)
                Button(onClick = { vm.ensureMasterSomuaLoaded(force = true) }) {
                    Text("📥 立即加载总骨架（未缓存将自动拉取）")
                }
            }
        }
        return
    }

    val somuas = meta.somuas
    val byId = remember(somuas) { somuas.associateBy { it.id } }
    var targetSomuaId by remember(somuas) { mutableStateOf(somuas.firstOrNull()?.id ?: "") }
    val partsState = remember(somuas) {
        mutableStateMapOf<String, String>().apply {
            val first = somuas.firstOrNull()
            if (first != null) {
                for (pk in ModesTables.SOMUA_PART_KEYS) {
                    if (first.partsAvail[pk] == true) put(pk, first.id)
                }
            }
        }
    }
    var parentA by remember(somuas) { mutableStateOf(somuas.firstOrNull()?.id ?: "") }
    var parentB by remember(somuas) { mutableStateOf(somuas.getOrNull(1)?.id ?: somuas.firstOrNull()?.id ?: "") }
    var pickingPartKey by remember { mutableStateOf<String?>(null) } // or "__target__", "__pA__", "__pB__"
    var showSaveDialog by remember { mutableStateOf(false) }
    var showImportDialog by remember { mutableStateOf(false) }
    var liveAnim by remember { mutableStateOf("await") }
    var liveExpr by remember { mutableStateOf("happy") }

    val activeSkinNames = ModesTables.SOMUA_PART_KEYS.mapNotNull { pk ->
        val sid = partsState[pk]?.trim().orEmpty()
        if (sid.isEmpty()) null else "$sid/$pk"
    }

    Column(Modifier.fillMaxSize()) {
        // Always-visible pinned live preview stage at top so DIY part swaps update in real time!
        Surface(color = BgElev, tonalElevation = 4.dp) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 10.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                EmbeddedMasterSomuaStage(
                    meta = meta,
                    pageLoader = { pn -> vm.modesEngine.extractMasterSomuaPagePng(pn) },
                    skinNames = activeSkinNames,
                    curAnim = liveAnim,
                    curExpr = liveExpr,
                    onOpenExportDialog = {
                        val nm = byId[targetSomuaId]?.name ?: "混血团子"
                        vm.openMasterSomuaStickerPreview("DIY·$nm", partsState.toMap())
                    },
                    modifier = Modifier.height(195.dp),
                )
                // Compact live action & expression switcher + quick blind-box / breed controls
                LazyRow(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(5.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    item {
                        FilledTonalButton(
                            onClick = {
                                for (pk in ModesTables.SOMUA_PART_KEYS) {
                                    val cands = somuas.filter { it.partsAvail[pk] == true }
                                    if (cands.isEmpty()) continue
                                    if (pk in ModesTables.REQUIRED_PARTS || Random.nextFloat() < 0.72f) {
                                        partsState[pk] = cands.random().id
                                    } else {
                                        partsState.remove(pk)
                                    }
                                }
                                vm.showSnack("🎲 盲盒已摇出一套全新 9 部件混血！")
                            },
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                        ) { Text("🎲 盲盒", fontSize = 11.5.sp) }
                    }
                    items(ModesTables.MASTER_ACTION_META, key = { "act_${it.first}" }) { (id, lbl) ->
                        FilterChip(
                            selected = liveAnim == id,
                            onClick = { liveAnim = id },
                            label = { Text(lbl, fontSize = 10.5.sp) },
                        )
                    }
                    items(ModesTables.MASTER_EXPR_META, key = { "exp_${it.first}" }) { (id, lbl) ->
                        FilterChip(
                            selected = liveExpr == id,
                            onClick = { liveExpr = id },
                            label = { Text("表情:$lbl", fontSize = 10.5.sp) },
                        )
                    }
                }
            }
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            // Parent breeding bar
            item {
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, AccentBlue.copy(alpha = 0.55f)),
                    shape = RoundedCornerShape(14.dp),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("💕 亲代「贴贴遗传」（选两只亲代随机继承 9 部件，上方实时可见）", fontWeight = FontWeight.Bold, fontSize = 12.5.sp, color = TextPrimary)
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                            OutlinedButton(
                                modifier = Modifier.weight(1f),
                                onClick = { pickingPartKey = "__pA__" },
                                contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp),
                            ) { Text("亲代A: ${byId[parentA]?.name ?: parentA}", fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                            OutlinedButton(
                                modifier = Modifier.weight(1f),
                                onClick = { pickingPartKey = "__pB__" },
                                contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp),
                            ) { Text("亲代B: ${byId[parentB]?.name ?: parentB}", fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                            FilledTonalButton(
                                onClick = {
                                    val a = byId[parentA]; val b = byId[parentB]
                                    for (pk in ModesTables.SOMUA_PART_KEYS) {
                                        val opts = listOfNotNull(
                                            a?.takeIf { it.partsAvail[pk] == true }?.id,
                                            b?.takeIf { it.partsAvail[pk] == true }?.id,
                                        )
                                        if (opts.isNotEmpty()) partsState[pk] = opts.random() else partsState.remove(pk)
                                    }
                                    vm.showSnack("💕 贴贴遗传完成！上方舞台已实时更新")
                                },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text("💕 遗传", fontSize = 11.sp) }
                        }
                    }
                }
            }

        // 9-Part Grid
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("9 部件自由搭配（点任意部件切换来源苏摩）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPrimary)
                    for ((pk, lbl) in ModesTables.SOMUA_PARTS) {
                        val sid = partsState[pk] ?: ""
                        val chosenName = if (sid.isEmpty()) "（无 / 不佩戴）" else "${byId[sid]?.name ?: "#$sid"} (#$sid)"
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(8.dp))
                                .background(BgDeep)
                                .clickable { pickingPartKey = pk }
                                .padding(horizontal = 10.dp, vertical = 8.dp),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = lbl + if (pk in ModesTables.REQUIRED_PARTS) " *" else "",
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 12.5.sp,
                                color = if (pk in ModesTables.REQUIRED_PARTS) AccentBlue else TextPrimary,
                            )
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(chosenName, fontSize = 12.sp, color = if (sid.isEmpty()) TextSec else AccentTeal, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                if (sid.isNotEmpty() && pk !in ModesTables.REQUIRED_PARTS) {
                                    IconButton(onClick = { partsState.remove(pk) }, modifier = Modifier.size(26.dp)) {
                                        Icon(Icons.Default.Close, null, tint = TextSec, modifier = Modifier.size(14.dp))
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // Apply to Game Card
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.6f)),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("写入游戏目标苏摩（自动内联 LinkedMesh + 同步部件开关）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPrimary)
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        OutlinedButton(
                            modifier = Modifier.weight(1f),
                            onClick = { pickingPartKey = "__target__" },
                        ) {
                            Text("覆写目标：${byId[targetSomuaId]?.name ?: targetSomuaId} (#$targetSomuaId)", fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                        Button(
                            enabled = targetSomuaId.isNotEmpty() && !vm.isBusy,
                            onClick = {
                                val tName = byId[targetSomuaId]?.name ?: targetSomuaId
                                vm.applySumoDiy(targetSomuaId, tName, partsState.toMap())
                            },
                        ) { Text("✨ 写入游戏", fontSize = 12.sp) }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilledTonalButton(modifier = Modifier.weight(1f), onClick = { showSaveDialog = true }) {
                            Text("💾 存入方案库", fontSize = 12.sp)
                        }
                        OutlinedButton(modifier = Modifier.weight(1f), onClick = { showImportDialog = true }) {
                            Text("📋 导入分享码", fontSize = 12.sp)
                        }
                    }
                }
            }
        }

        // Local DIY Vault
        if (vm.sumoVault.isNotEmpty()) {
            item {
                Text("📚 本地捏团子方案库（${vm.sumoVault.size} 套，与 PC 分享码互通）", fontWeight = FontWeight.Bold, fontSize = 13.sp, color = TextPrimary)
            }
            items(vm.sumoVault, key = { it.id }) { preset ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(10.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(preset.name, fontWeight = FontWeight.Bold, fontSize = 13.sp, color = TextPrimary)
                            Text("${preset.parts.size} 个部件 · ${preset.createdAt}", fontSize = 11.sp, color = TextSec)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            FilledTonalButton(
                                onClick = {
                                    partsState.clear()
                                    partsState.putAll(preset.parts)
                                    vm.showSnack("已载入方案「${preset.name}」")
                                },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text("载入", fontSize = 11.sp) }
                            IconButton(onClick = {
                                val code = vm.modesEngine.exportSumoDiyShareCode(preset)
                                val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                                cm.setPrimaryClip(ClipData.newPlainText("SeerSkin Sumo DIY", code))
                                vm.showSnack("已复制「${preset.name}」分享码（PC/安卓通用）")
                            }) { Icon(Icons.Default.ContentCopy, null, tint = AccentBlue, modifier = Modifier.size(18.dp)) }
                            IconButton(onClick = { vm.deleteSumoDiyPreset(preset.id) }) {
                                Icon(Icons.Default.Delete, null, tint = AccentDanger, modifier = Modifier.size(18.dp))
                            }
                        }
                    }
                }
            }
        }
        }
    }

    // Somua Picker Dialog
    pickingPartKey?.let { pk ->
        var q by remember { mutableStateOf("") }
        val isPart = !pk.startsWith("__")
        val list = somuas.filter { s ->
            val okAvail = !isPart || s.partsAvail[pk] == true
            val okQ = q.isBlank() || s.name.contains(q, ignoreCase = true) || s.id.contains(q)
            okAvail && okQ
        }
        AlertDialog(
            onDismissRequest = { pickingPartKey = null },
            title = {
                Text(
                    when (pk) {
                        "__target__" -> "选择要覆写的目标苏摩"
                        "__pA__" -> "选择亲代 A"
                        "__pB__" -> "选择亲代 B"
                        else -> "选择「${ModesTables.SOMUA_PARTS.firstOrNull { it.first == pk }?.second ?: pk}」来源"
                    },
                    fontSize = 15.sp,
                )
            },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(value = q, onValueChange = { q = it }, singleLine = true, placeholder = { Text("搜索名称或编号") })
                    LazyColumn(modifier = Modifier.heightIn(max = 320.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        items(list, key = { it.id }) { s ->
                            Surface(
                                modifier = Modifier.fillMaxWidth().clickable {
                                    when (pk) {
                                        "__target__" -> targetSomuaId = s.id
                                        "__pA__" -> parentA = s.id
                                        "__pB__" -> parentB = s.id
                                        else -> partsState[pk] = s.id
                                    }
                                    pickingPartKey = null
                                },
                                shape = RoundedCornerShape(8.dp),
                                color = BgDeep,
                            ) {
                                Row(Modifier.padding(10.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text(s.name, fontSize = 13.sp, color = TextPrimary)
                                    Text("#${s.id}", fontSize = 11.5.sp, color = TextSec)
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { pickingPartKey = null }) { Text("关闭") } },
        )
    }

    if (showSaveDialog) {
        var nameInput by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { showSaveDialog = false },
            title = { Text("保存混血方案", fontSize = 15.sp) },
            text = {
                OutlinedTextField(
                    value = nameInput,
                    onValueChange = { nameInput = it },
                    singleLine = true,
                    label = { Text("方案名称") },
                )
            },
            confirmButton = {
                Button(onClick = {
                    vm.saveSumoDiyPreset(nameInput, partsState.toMap())
                    showSaveDialog = false
                }) { Text("保存") }
            },
            dismissButton = { TextButton(onClick = { showSaveDialog = false }) { Text("取消") } },
        )
    }

    if (showImportDialog) {
        var codeInput by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { showImportDialog = false },
            title = { Text("导入分享码 (JSON)", fontSize = 15.sp) },
            text = {
                OutlinedTextField(
                    value = codeInput,
                    onValueChange = { codeInput = it },
                    maxLines = 5,
                    label = { Text("粘贴 PC 或安卓分享码") },
                )
            },
            confirmButton = {
                Button(onClick = {
                    vm.importSumoDiyShareCode(codeInput)
                    showImportDialog = false
                }) { Text("导入") }
            },
            dismissButton = { TextButton(onClick = { showImportDialog = false }) { Text("取消") } },
        )
    }
}

@Composable
private fun SumoDialoguesSubTab(vm: StudioViewModel) {
    val snap = vm.sumoDialogues
    if (snap == null) {
        Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
            Button(onClick = { vm.ensureSumoDialoguesLoaded(force = true) }) {
                Text("📥 载入苏摩随机台词表")
            }
        }
        return
    }

    val actions = remember(snap) { snap.actions.toMutableStateList() }
    val stories = remember(snap) { snap.stories.toMutableStateList() }
    var search by remember { mutableStateOf("") }
    var editingIdx by remember { mutableStateOf<Int?>(null) }

    val visibleIndices = remember(actions.size, search) {
        val q = search.trim().lowercase()
        actions.indices.filter { idx ->
            val r = actions[idx]
            val who = if (r.petId > 0) (snap.dangoNames[r.petId] ?: "#${r.petId}") else "通用"
            q.isEmpty() || r.text.lowercase().contains(q) || who.lowercase().contains(q)
        }
    }

    Column(Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(12.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            OutlinedTextField(
                value = search,
                onValueChange = { search = it },
                modifier = Modifier.weight(1f),
                singleLine = true,
                placeholder = { Text("搜台词内容或苏摩名（${actions.size} 条）", fontSize = 12.sp) },
            )
            Button(
                enabled = !vm.isBusy,
                onClick = { vm.saveSumoDialogues(actions.toList(), stories.toList()) },
            ) { Text("💾 写入游戏", fontSize = 12.sp) }
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            items(visibleIndices, key = { actions[it].id }) { idx ->
                val row = actions[idx]
                val who = if (row.petId > 0) (snap.dangoNames[row.petId] ?: "#${row.petId}") else "通用（所有苏摩）"
                val cond = ModesTables.COND_TYPE_LABELS[row.condType] ?: "条件 ${row.condType}"
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier.fillMaxWidth().clickable { editingIdx = idx },
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(who, fontSize = 11.5.sp, fontWeight = FontWeight.Bold, color = AccentBlue)
                            Text("权重 ${row.weight} · $cond", fontSize = 10.5.sp, color = TextSec)
                        }
                        Text(row.text, fontSize = 13.sp, color = TextPrimary)
                    }
                }
            }
        }
    }

    editingIdx?.let { idx ->
        val row = actions[idx]
        var txt by remember(idx) { mutableStateOf(row.text) }
        var wt by remember(idx) { mutableStateOf(row.weight.toString()) }
        AlertDialog(
            onDismissRequest = { editingIdx = null },
            title = { Text("编辑随机台词 #${row.id}", fontSize = 15.sp) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(value = txt, onValueChange = { txt = it }, label = { Text("台词内容") }, maxLines = 4)
                    OutlinedTextField(value = wt, onValueChange = { wt = it }, label = { Text("随机权重") }, singleLine = true)
                }
            },
            confirmButton = {
                Button(onClick = {
                    actions[idx] = row.copy(text = txt, weight = wt.toIntOrNull()?.coerceAtLeast(1) ?: row.weight)
                    editingIdx = null
                }) { Text("确认修改") }
            },
            dismissButton = { TextButton(onClick = { editingIdx = null }) { Text("取消") } },
        )
    }
}
