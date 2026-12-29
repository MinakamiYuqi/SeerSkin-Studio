package com.minakami.seerskin.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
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
import androidx.compose.foundation.shape.RoundedCornerShape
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
import com.minakami.seerskin.core.AndroidSkinEngine
import com.minakami.seerskin.core.BattleResultPatcher
import com.minakami.seerskin.core.ModesEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private val TextPri: Color get() = TextPrimary

/**
 * Android v1.8.0 three major studio sections integrated inside `工坊 → 🎨 界面·装扮`:
 *  4) 💥 战斗结算排版（内置 5 套 1080p 透明前景框预设 + 2 套无框版式 + 一键导入 PC `.seerskin_result.zip`）
 *  5) 🖼️ 精灵立绘 & 专属战斗框（5,872 只精灵半身/全身立绘换图互换 + 专属战斗头像框/印记 Buff）
 *  6) 🎙️ 5 槽配音 & 看板语音（登场语音含 3D 战斗门控 + 任意技能配音 + 主界面看板台词与语音）
 */
@Composable
fun BattleResultStudioSection(vm: StudioViewModel) {
    val ctx = LocalContext.current
    val presets = remember { BattleResultPatcher.builtinPresets() }
    val activeRec = vm.activeModes.firstOrNull { it.id == "style_bresult::pve" }

    val zipPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri != null) {
            vm.importAndApplyBattleResultZip(uri)
        }
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (activeRec != null) Color(0xFF14B8A6) else BorderBlue),
                shape = RoundedCornerShape(12.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text("💥 战斗结算版式 & P5R 前景框", fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = TextPri)
                            Text(
                                activeRec?.let { "当前生效：${it.label.removePrefix("战斗结算排版：")}（${it.detail}）" }
                                    ?: "内置 5 套 1080p 真透明前景框开箱即用，也支持导入 PC 端导出的 .seerskin_result.zip 模板包！",
                                fontSize = 11.5.sp,
                                color = if (activeRec != null) Color(0xFF2DD4BF) else TextSec,
                            )
                        }
                        if (activeRec != null) {
                            OutlinedButton(
                                onClick = { vm.restoreStyleRecord(activeRec.id) },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                            ) { Text("↩️ 还原官方", fontSize = 11.5.sp) }
                        }
                    }
                    Button(
                        onClick = { zipPicker.launch(arrayOf("application/zip", "application/octet-stream", "*/*")) },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("📦 一键导入 PC 模板包 (.seerskin_result.zip) 并生效", fontSize = 12.5.sp)
                    }
                    Text(
                        "💡 提示：结算画面优先展示精灵「半身像」，搭配旁边「🖼️ 精灵立绘」换上自定义插画效果更炸裂！",
                        fontSize = 11.sp,
                        color = TextSec,
                    )
                }
            }
        }

        items(presets, key = { it.id }) { preset ->
            val assetFn = preset.overlayPath
                .takeIf { it.startsWith(BattleResultPatcher.BUILTIN_PREFIX) }
                ?.removePrefix(BattleResultPatcher.BUILTIN_PREFIX)
            var thumbBmp by remember(assetFn) { mutableStateOf<Bitmap?>(null) }
            LaunchedEffect(assetFn) {
                if (assetFn != null) {
                    thumbBmp = withContext(Dispatchers.IO) {
                        runCatching {
                            val opts = BitmapFactory.Options().apply { inSampleSize = 3 }
                            ctx.assets.open("battle_result_presets/$assetFn").use {
                                BitmapFactory.decodeStream(it, null, opts)
                            }
                        }.getOrNull()
                    }
                }
            }
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(12.dp),
            ) {
                Column(Modifier.padding(11.dp), verticalArrangement = Arrangement.spacedBy(7.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(preset.name, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = TextPri)
                            if (preset.shortTag.isNotEmpty()) {
                                Surface(color = BgAccentPill, shape = RoundedCornerShape(6.dp)) {
                                    Text(
                                        preset.shortTag,
                                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                                        fontSize = 10.sp,
                                        color = TextAccentPill,
                                    )
                                }
                            }
                        }
                        FilledTonalButton(
                            onClick = { vm.applyBattleResultPreset(preset.id, preset.name) },
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                        ) { Text("⚡ 立即套用", fontSize = 12.sp) }
                    }
                    val bmp = thumbBmp
                    if (bmp != null && !bmp.isRecycled) {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .aspectRatio(16f / 9f)
                                .clip(RoundedCornerShape(8.dp))
                                .background(Color(0xFF0B1220))
                                .border(1.dp, BorderBlue, RoundedCornerShape(8.dp)),
                        ) {
                            Image(
                                bitmap = bmp.asImageBitmap(),
                                contentDescription = preset.name,
                                modifier = Modifier.fillMaxSize(),
                                contentScale = ContentScale.Fit,
                            )
                        }
                    }
                    Text(preset.desc, fontSize = 11.5.sp, color = TextSec)
                }
            }
        }
    }
}

@Composable
fun PetArtAndBattleFxSection(
    vm: StudioViewModel,
    launchCroppedPick: (String, Int, Int, (Bitmap) -> Unit) -> Unit,
) {
    var mode by remember { mutableIntStateOf(0) } // 0=pet_half, 1=pet_body, 2=headframe, 3=signbuff, 4=pettype
    var query by remember { mutableStateOf("") }
    var petItems by remember { mutableStateOf<List<ModesEngine.PetArtItem>>(emptyList()) }
    var bfxItems by remember { mutableStateOf<List<ModesEngine.BattleFxItem>>(emptyList()) }
    var loading by remember { mutableStateOf(false) }
    var swapTarget by remember { mutableStateOf<ModesEngine.PetArtItem?>(null) }
    var swapSearch by remember { mutableStateOf("") }
    var swapCandidates by remember { mutableStateOf<List<ModesEngine.PetArtItem>>(emptyList()) }
    val refreshKey = vm.activeModes.size

    LaunchedEffect(mode, query, refreshKey) {
        loading = true
        if (mode == 0 || mode == 1) {
            petItems = withContext(Dispatchers.IO) { vm.modesEngine.listPetArtItems(query, limit = 80) }
        } else {
            val k = when (mode) {
                2 -> "headframe"
                3 -> "signbuff"
                else -> "pettype"
            }
            val lim = if (mode == 4) 160 else 80
            bfxItems = withContext(Dispatchers.IO) { vm.modesEngine.listBattleFxItems(k, query, limit = lim) }
        }
        loading = false
    }

    LaunchedEffect(swapTarget, swapSearch) {
        if (swapTarget != null) {
            swapCandidates = withContext(Dispatchers.IO) { vm.modesEngine.listPetArtItems(swapSearch, limit = 40) }
        }
    }

    swapTarget?.let { tgt ->
        val artKind = if (mode == 0) "pet_half" else "pet_body"
        val kindCn = if (mode == 0) "半身像" else "全身立绘"
        AlertDialog(
            onDismissRequest = { swapTarget = null },
            title = { Text("🔄 互换「${tgt.name}」$kindCn", fontSize = 15.sp, fontWeight = FontWeight.Bold) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        value = swapSearch,
                        onValueChange = { swapSearch = it },
                        singleLine = true,
                        placeholder = { Text("搜目标精灵名/序号...", fontSize = 12.sp) },
                        modifier = Modifier.fillMaxWidth(),
                    )
                    LazyColumn(modifier = Modifier.height(280.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        items(swapCandidates.filter {
                            if (artKind == "pet_half") it.hasHalf else it.hasBody
                        }, key = { it.pid }) { src ->
                            Surface(
                                color = BgElev,
                                shape = RoundedCornerShape(8.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clickable {
                                        swapTarget = null
                                        vm.swapPetArtOfficial(artKind, tgt, src)
                                    },
                            ) {
                                Row(Modifier.padding(10.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text("${src.name} (#${src.pid})", fontSize = 13.sp, color = TextPri)
                                    Text("选它 →", fontSize = 12.sp, color = AccentBlue)
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { swapTarget = null }) { Text("关闭") } },
        )
    }

    Column(Modifier.fillMaxSize()) {
        LazyRow(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            val modes = listOf(
                0 to "🖼️ 半身像",
                1 to "🧍 全身立绘",
                2 to "⚔️ 专属战斗框",
                3 to "🔖 专属印记",
                4 to "⚡ 属性图标(142)",
            )
            items(modes) { (idx, lbl) ->
                FilterChip(
                    selected = mode == idx,
                    onClick = { mode = idx },
                    label = { Text(lbl, fontSize = 11.5.sp) },
                )
            }
        }
        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            singleLine = true,
            placeholder = {
                Text(
                    if (mode == 4) "搜属性中文名或序号（如 混沌 / 圣灵 / 草 / 火 / 属性）..." else "搜精灵中文名 / 序号 / 印记名...",
                    fontSize = 12.5.sp,
                )
            },
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 4.dp),
        )

        if (loading) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(modifier = Modifier.size(28.dp))
            }
            return
        }

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (mode == 0 || mode == 1) {
                val artKind = if (mode == 0) "pet_half" else "pet_body"
                val filtered = petItems.filter { if (mode == 0) it.hasHalf else it.hasBody }
                items(filtered, key = { "${artKind}_${it.pid}" }) { item ->
                    val bn = if (mode == 0) item.halfBundle else item.bodyBundle
                    val modified = if (mode == 0) item.modifiedHalf else item.modifiedBody
                    val cropW = if (mode == 0) 336 else 512
                    val cropH = if (mode == 0) 560 else 512
                    var bmp by remember(artKind, item.pid, refreshKey) { mutableStateOf<Bitmap?>(null) }
                    LaunchedEffect(artKind, item.pid, refreshKey) {
                        bmp = withContext(Dispatchers.IO) { vm.modesEngine.loadPetArtPreview(artKind, item.pid, bn) }
                    }
                    Card(
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(1.dp, if (modified) Color(0xFF14B8A6) else BorderBlue),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Row(
                            modifier = Modifier.padding(10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(width = if (mode == 0) 52.dp else 60.dp, height = if (mode == 0) 80.dp else 60.dp)
                                    .clip(RoundedCornerShape(8.dp))
                                    .background(Color(0xFF0E172A))
                                    .border(1.dp, BorderBlue, RoundedCornerShape(8.dp)),
                                contentAlignment = Alignment.Center,
                            ) {
                                val b = bmp
                                if (b != null && !b.isRecycled) {
                                    Image(
                                        bitmap = b.asImageBitmap(),
                                        contentDescription = item.name,
                                        modifier = Modifier.fillMaxSize(),
                                        contentScale = if (mode == 0) ContentScale.Crop else ContentScale.Fit,
                                    )
                                } else {
                                    Text("#${item.pid}", fontSize = 10.sp, color = TextSec)
                                }
                            }
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(item.name, fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPri, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text("#${item.pid} · ${if (mode == 0) "半身像 168×280" else "全身立绘"}${if (modified) " · 已改" else ""}", fontSize = 11.sp, color = TextSec)
                                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                    FilledTonalButton(
                                        onClick = {
                                            launchCroppedPick("裁剪「${item.name}」${if (mode == 0) "半身像" else "全身立绘"}", cropW, cropH) { cropped ->
                                                vm.replacePetArt(artKind, item.pid, item.name, bn, cropped)
                                            }
                                        },
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                    ) { Text("📷 换图", fontSize = 11.5.sp) }
                                    OutlinedButton(
                                        onClick = { swapSearch = ""; swapTarget = item },
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                    ) { Text("🔄 互换", fontSize = 11.5.sp) }
                                    if (modified) {
                                        OutlinedButton(
                                            onClick = { vm.restoreStyleRecord("style_img::${artKind}::${item.pid}") },
                                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                                        ) { Text("↩️", fontSize = 11.5.sp) }
                                    }
                                }
                            }
                        }
                    }
                }
            } else {
                items(bfxItems, key = { "${it.bundleName}_${it.spriteName}" }) { item ->
                    var bmp by remember(item.bundleName, item.spriteName, refreshKey) { mutableStateOf<Bitmap?>(null) }
                    LaunchedEffect(item.bundleName, item.spriteName, refreshKey) {
                        bmp = withContext(Dispatchers.IO) { vm.modesEngine.loadBattleFxPreview(item.bundleName, item.spriteName) }
                    }
                    Card(
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(1.dp, if (item.modified) Color(0xFF14B8A6) else BorderBlue),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Row(
                            modifier = Modifier.padding(10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(56.dp)
                                    .clip(RoundedCornerShape(8.dp))
                                    .background(Color(0xFF0E172A))
                                    .border(1.dp, BorderBlue, RoundedCornerShape(8.dp)),
                                contentAlignment = Alignment.Center,
                            ) {
                                val b = bmp
                                if (b != null && !b.isRecycled) {
                                    Image(bitmap = b.asImageBitmap(), contentDescription = item.title, modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                                }
                            }
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                Text(item.title, fontWeight = FontWeight.Bold, fontSize = 13.sp, color = TextPri, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                if (item.petNames.isNotEmpty()) {
                                    Text("关联精灵：${item.petNames}", fontSize = 11.sp, color = Color(0xFF38BDF8), maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                                if (item.desc.isNotEmpty()) {
                                    Text(item.desc, fontSize = 10.5.sp, color = TextSec, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                }
                            }
                            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                FilledTonalButton(
                                    onClick = {
                                        launchCroppedPick("替换「${item.title}」", 256, 256) { cropped ->
                                            vm.replaceBattleFxSprite(item, cropped)
                                        }
                                    },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                ) { Text("📷 换图", fontSize = 11.5.sp) }
                                if (item.modified) {
                                    OutlinedButton(
                                        onClick = { vm.restoreStyleRecord("style_img::bfx_${item.kind}::${item.spriteName}") },
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                    ) { Text("↩️ 还原", fontSize = 11.sp) }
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
fun VoiceAndSignboardSection(vm: StudioViewModel) {
    var subMode by remember { mutableIntStateOf(0) } // 0=5-slot pet voice, 1=signboard voice
    var petQuery by remember { mutableStateOf("") }
    var selectedPetId by remember { mutableStateOf("") }
    var selectedPetName by remember { mutableStateOf("") }
    var skillProfile by remember { mutableStateOf<AndroidSkinEngine.PetSkillProfile?>(null) }
    var battleOnlyGate by remember { mutableStateOf(true) }
    var speedGuard by remember { mutableFloatStateOf(2.0f) }

    // Pending audio pick target
    var pendingAudioAction by remember { mutableStateOf<((Uri) -> Unit)?>(null) }
    val audioPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri != null) {
            pendingAudioAction?.invoke(uri)
        }
        pendingAudioAction = null
    }

    fun pickAudio(onPicked: (Uri) -> Unit) {
        pendingAudioAction = onPicked
        audioPicker.launch(arrayOf("audio/*", "*/*"))
    }

    // Signboard state
    var sbBubble by remember { mutableStateOf("") }
    var sbPickedAudioUri by remember { mutableStateOf<Uri?>(null) }
    var sbEntries by remember { mutableStateOf<List<ModesEngine.SignboardItemView>>(emptyList()) }
    var sbSearch by remember { mutableStateOf("") }

    val matchingPets = remember(vm.catalog, petQuery) {
        val q = petQuery.trim().lowercase()
        vm.catalog.filter {
            it.cached && (q.isEmpty() || it.name.lowercase().contains(q) || it.id.contains(q))
        }.take(24)
    }

    LaunchedEffect(selectedPetId) {
        skillProfile = if (selectedPetId.isNotEmpty()) {
            vm.loadPetSkills(selectedPetId)
        } else null
    }

    LaunchedEffect(subMode, sbSearch, vm.activeModes.size) {
        if (subMode == 1) {
            sbEntries = withContext(Dispatchers.IO) { vm.modesEngine.listSignboardEntries(sbSearch) }
        }
    }

    Column(Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            FilterChip(
                selected = subMode == 0,
                onClick = { subMode = 0 },
                label = { Text("🎙️ 精灵登场 & 5槽技能配音台", fontSize = 12.sp) },
            )
            FilterChip(
                selected = subMode == 1,
                onClick = { subMode = 1 },
                label = { Text("🗣️ 主界面看板台词 & 语音", fontSize = 12.sp) },
            )
        }

        if (subMode == 0) {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(1.dp, BorderBlue),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("1. 选择要配音的精灵（支持 MP3 / M4A / WAV / FLAC）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPri)
                            OutlinedTextField(
                                value = petQuery,
                                onValueChange = { petQuery = it },
                                singleLine = true,
                                placeholder = { Text("搜已缓存精灵名或序号...", fontSize = 12.sp) },
                                modifier = Modifier.fillMaxWidth(),
                            )
                            if (selectedPetId.isNotEmpty()) {
                                Text("已选精灵：$selectedPetName (#$selectedPetId)", fontSize = 12.5.sp, color = Color(0xFF2DD4BF), fontWeight = FontWeight.Bold)
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth()) {
                                matchingPets.take(5).forEach { p ->
                                    AssistChip(
                                        onClick = {
                                            selectedPetId = p.id
                                            selectedPetName = p.name
                                        },
                                        label = { Text(p.name.take(6), fontSize = 11.sp) },
                                    )
                                }
                            }
                        }
                    }
                }

                if (selectedPetId.isNotEmpty()) {
                    val pidInt = selectedPetId.toIntOrNull() ?: 0
                    item {
                        Card(
                            colors = CardDefaults.cardColors(containerColor = BgCard),
                            border = BorderStroke(1.dp, Color(0xFF3B82F6)),
                            shape = RoundedCornerShape(12.dp),
                        ) {
                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text("2. 登场语音（注入精灵本体 AudioSource）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPri)
                                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
                                    Text("仅战斗内触发（3D 空间门控防背包误播）", fontSize = 12.sp, color = TextSec)
                                    Switch(checked = battleOnlyGate, onCheckedChange = { battleOnlyGate = it })
                                }
                                Button(
                                    onClick = {
                                        pickAudio { uri ->
                                            vm.applyPetEntranceVoice(pidInt, selectedPetName, uri, battleOnlyGate)
                                        }
                                    },
                                    modifier = Modifier.fillMaxWidth(),
                                ) { Text("🎵 选本地音频 → 注入登场语音", fontSize = 12.5.sp) }
                            }
                        }
                    }

                    item {
                        Card(
                            colors = CardDefaults.cardColors(containerColor = BgCard),
                            border = BorderStroke(1.dp, BorderBlue),
                            shape = RoundedCornerShape(12.dp),
                        ) {
                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically,
                                ) {
                                    Text("3. 技能配音槽位（虚拟透明技能包）", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPri)
                                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                        listOf(1.0f to "1x", 2.0f to "2x", 3.0f to "3x").forEach { (g, l) ->
                                            FilterChip(
                                                selected = speedGuard == g,
                                                onClick = { speedGuard = g },
                                                label = { Text(l, fontSize = 10.5.sp) },
                                            )
                                        }
                                    }
                                }
                                val skills = skillProfile?.skills ?: emptyList()
                                if (skills.isEmpty()) {
                                    Text("未读取到该精灵技能表（可能为特殊形态）", fontSize = 12.sp, color = TextSec)
                                } else {
                                    skills.take(18).forEach { sk ->
                                        Surface(
                                            color = BgElev,
                                            shape = RoundedCornerShape(8.dp),
                                            modifier = Modifier.fillMaxWidth(),
                                        ) {
                                            Row(
                                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 7.dp),
                                                verticalAlignment = Alignment.CenterVertically,
                                                horizontalArrangement = Arrangement.SpaceBetween,
                                            ) {
                                                Column(Modifier.weight(1f)) {
                                                    Text(
                                                        (if (sk.isFifth) "⭐ [第五] " else "") + sk.name,
                                                        fontWeight = FontWeight.Bold,
                                                        fontSize = 12.5.sp,
                                                        color = if (sk.isFifth) Color(0xFFFBBF24) else TextPri,
                                                    )
                                                    Text("#${sk.id} · ${sk.categoryLabel} · 威力 ${sk.power}", fontSize = 11.sp, color = TextSec)
                                                }
                                                FilledTonalButton(
                                                    onClick = {
                                                        pickAudio { uri ->
                                                            vm.applyPetSkillVoice(pidInt, selectedPetName, sk.id, sk.name, uri, speedGuard)
                                                        }
                                                    },
                                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                                                ) { Text("🎙️ 配音", fontSize = 11.5.sp) }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        } else {
            // Sub-mode 1: Main-Screen Signboard Voice & Bubble Text
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                item {
                    Card(
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(1.dp, Color(0xFF14B8A6)),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("🗣️ 定制主界面看板台词 & 语音（Signboard.bytes）", fontWeight = FontWeight.Bold, fontSize = 14.sp, color = TextPri)
                            OutlinedTextField(
                                value = petQuery,
                                onValueChange = { petQuery = it },
                                singleLine = true,
                                placeholder = { Text("搜要放到主页的精灵名或序号...", fontSize = 12.sp) },
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                matchingPets.take(4).forEach { p ->
                                    AssistChip(
                                        onClick = { selectedPetId = p.id; selectedPetName = p.name },
                                        label = { Text(p.name.take(6), fontSize = 11.sp) },
                                    )
                                }
                            }
                            if (selectedPetId.isNotEmpty()) {
                                Text("目标精灵：$selectedPetName (#$selectedPetId)", fontSize = 12.sp, color = Color(0xFF2DD4BF), fontWeight = FontWeight.Bold)
                            }
                            OutlinedTextField(
                                value = sbBubble,
                                onValueChange = { sbBubble = it },
                                label = { Text("主界面点击精灵冒泡台词", fontSize = 12.sp) },
                                placeholder = { Text("例如：欢迎回到赛尔号，船长！", fontSize = 12.sp) },
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedButton(
                                    onClick = { pickAudio { uri -> sbPickedAudioUri = uri } },
                                    modifier = Modifier.weight(1f),
                                ) {
                                    Text(if (sbPickedAudioUri != null) "✅ 已选语音音频" else "🎵 选本地语音（可选）", fontSize = 12.sp)
                                }
                                Button(
                                    enabled = selectedPetId.isNotEmpty() && (sbBubble.isNotBlank() || sbPickedAudioUri != null),
                                    onClick = {
                                        val pidInt = selectedPetId.toIntOrNull() ?: return@Button
                                        vm.applySignboardVoice(pidInt, selectedPetName, sbBubble, sbPickedAudioUri)
                                        sbPickedAudioUri = null
                                    },
                                    modifier = Modifier.weight(1f),
                                ) { Text("⚡ 写入主页看板", fontSize = 12.sp) }
                            }
                        }
                    }
                }

                item {
                    OutlinedTextField(
                        value = sbSearch,
                        onValueChange = { sbSearch = it },
                        singleLine = true,
                        placeholder = { Text("筛选现有看板记录（精灵名/台词）...", fontSize = 12.sp) },
                        modifier = Modifier.fillMaxWidth(),
                    )
                }

                items(sbEntries.take(40), key = { "sb_${it.id}_${it.petId}" }) { row ->
                    Card(
                        colors = CardDefaults.cardColors(containerColor = BgCard),
                        border = BorderStroke(1.dp, if (row.isCustom) Color(0xFF14B8A6) else BorderBlue),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Row(
                            modifier = Modifier.padding(10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text(
                                    "${row.petName} (#${row.petId})" + if (row.isCustom) " · 自定义" else "",
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 13.sp,
                                    color = if (row.isCustom) Color(0xFF2DD4BF) else TextPri,
                                )
                                Text(row.content, fontSize = 12.sp, color = TextSec)
                                if (row.voice.isNotEmpty()) {
                                    Text("🔊 语音：${row.voice}", fontSize = 10.5.sp, color = Color(0xFF60A5FA))
                                }
                            }
                            if (row.isCustom) {
                                OutlinedButton(
                                    onClick = { vm.restoreStyleRecord("style_signboard::${row.petId}") },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                                ) { Text("↩️ 还原", fontSize = 11.sp) }
                            }
                        }
                    }
                }
            }
        }
    }
}
