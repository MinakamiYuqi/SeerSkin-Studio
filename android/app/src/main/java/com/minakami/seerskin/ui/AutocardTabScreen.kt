package com.minakami.seerskin.ui

import android.media.MediaPlayer
import android.view.Surface
import android.view.TextureView
import android.graphics.SurfaceTexture
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.minakami.seerskin.core.ModesEngine
import com.minakami.seerskin.core.ModesTables
import kotlinx.coroutines.launch
import java.io.File

/**
 * 🃏 群星牌 & 小小精灵全能工坊 Tab（Android v1.4.0）
 * 5 子页：
 *  0) 🗺️ 棋盘（4 套 3D 棋盘互换 + 选图预览同步）
 *  1) 🧸 小小精灵（24 位互换 + Spine 动作与透明 GIF/PNG 存相册）
 *  2) 🃏 卡牌与异画（410 张卡面/异画零损互换 + 自定义图片直替 + 箔金材质/传说静态同步）
 *  3) 🦸 英雄（55 位英雄 Spine/立绘/头像互换 + 动作与透明 GIF/PNG 存相册）
 *  4) 🎭 小小精灵工坊（UI 4图替换 / 大招影院播放与替换 / 73 条试音室替换 / 顶配 DIY 组装台）
 */
@Composable
fun AutocardTabScreen(vm: StudioViewModel) {
    val subTab = vm.selectedAutocardSubTab

    LaunchedEffect(vm.gameValid) {
        if (vm.gameValid) vm.ensureAutocardLoaded()
    }

    Column(Modifier.fillMaxSize()) {
        ScrollableTabRow(
            selectedTabIndex = subTab,
            containerColor = BgElev,
            contentColor = AccentBlue,
            edgePadding = 8.dp,
        ) {
            listOf("🗺️ 棋盘", "🧸 小小精灵", "🃏 卡牌与异画", "🦸 英雄", "🎭 小小精灵工坊").forEachIndexed { i, title ->
                Tab(
                    selected = subTab == i,
                    onClick = { vm.selectedAutocardSubTab = i },
                    text = { Text(title, fontSize = 12.5.sp, maxLines = 1) },
                )
            }
        }

        if (!vm.gameValid) {
            Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
                Text("请先在「管理 → 权限设置」完成游戏目录授权后再使用群星牌换肤。", color = TextSec, fontSize = 13.sp)
            }
            return
        }

        val cat = vm.autocardCatalog
        if (cat == null) {
            Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
                Button(onClick = { vm.ensureAutocardLoaded(force = true) }) {
                    Text("📥 载入群星牌全系图鉴")
                }
            }
            return
        }

        when (subTab) {
            0 -> AutocardScenesSubTab(vm, cat.scenes)
            1 -> AutocardPlayersSubTab(vm, cat.players)
            2 -> AutocardCardsSubTab(vm, cat.cards)
            3 -> AutocardRolesSubTab(vm, cat.roles)
            4 -> LittleHeroWorkshopSubTab(vm)
        }
    }
}

@Composable
private fun AutocardScenesSubTab(vm: StudioViewModel, scenes: List<ModesEngine.AutocardSceneItem>) {
    var target by remember { mutableStateOf<ModesEngine.AutocardSceneItem?>(null) }
    var source by remember { mutableStateOf<ModesEngine.AutocardSceneItem?>(null) }
    var syncBg by remember { mutableStateOf(true) }

    Column(Modifier.fillMaxSize()) {
        Surface(color = BgCard, tonalElevation = 4.dp) {
            Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (target != null) AccentBlue else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("被替换棋盘", fontSize = 10.sp, color = TextSec)
                            Text(target?.name ?: "点下方「设为目标」", fontSize = 12.5.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1)
                        }
                    }
                    Icon(Icons.Default.ArrowForward, null, tint = AccentBlue, modifier = Modifier.size(18.dp))
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (source != null) AccentTeal else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("换成此棋盘", fontSize = 10.sp, color = TextSec)
                            Text(source?.name ?: "点下方「设为外观」", fontSize = 12.5.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1)
                        }
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clickable { syncBg = !syncBg }) {
                        Checkbox(checked = syncBg, onCheckedChange = { syncBg = it })
                        Text("同步选图预览背景", fontSize = 12.sp, color = TextSec)
                    }
                    Button(
                        enabled = target != null && source != null && !vm.isBusy,
                        onClick = { vm.swapAutocardScene(target!!, source!!, syncBg) },
                    ) { Text("✨ 一键替换棋盘", fontSize = 12.sp) }
                }
            }
        }

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            items(scenes, key = { it.res }) { sc ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            ModeThumbBox(vm, "ac_scene", sc.res, sizeDp = 64, allowCdnPull = false)
                            Column(Modifier.weight(1f)) {
                                Text(sc.name, fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = TextPrimary)
                                Text("${sc.tag} · ${sc.res}", fontSize = 11.sp, color = AccentBlue)
                                if (sc.desc.isNotBlank()) Text(sc.desc, fontSize = 11.5.sp, color = TextSec, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(modifier = Modifier.weight(1f), onClick = { target = sc }) { Text("设为目标", fontSize = 12.sp) }
                            Button(modifier = Modifier.weight(1f), onClick = { source = sc }) { Text("设为外观", fontSize = 12.sp) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AutocardPlayersSubTab(vm: StudioViewModel, players: List<ModesEngine.AutocardPlayerItem>) {
    var search by remember { mutableStateOf("") }
    var target by remember { mutableStateOf<ModesEngine.AutocardPlayerItem?>(null) }
    var source by remember { mutableStateOf<ModesEngine.AutocardPlayerItem?>(null) }
    var syncUi by remember { mutableStateOf(true) }
    var syncConfig by remember { mutableStateOf(true) }

    val filtered = remember(players, search) {
        val q = search.trim().lowercase()
        players.filter { q.isEmpty() || it.name.lowercase().contains(q) || it.id.contains(q) || it.res.lowercase().contains(q) || it.rarity.lowercase().contains(q) }
    }

    Column(Modifier.fillMaxSize()) {
        Surface(color = BgCard, tonalElevation = 4.dp) {
            Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (target != null) AccentBlue else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("被替换小小精灵", fontSize = 10.sp, color = TextSec)
                            Text(target?.name ?: "点下方「设为目标」", fontSize = 12.5.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1)
                        }
                    }
                    Icon(Icons.Default.ArrowForward, null, tint = AccentBlue, modifier = Modifier.size(18.dp))
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (source != null) AccentTeal else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("换成此小小精灵", fontSize = 10.sp, color = TextSec)
                            Text(source?.name ?: "点下方「设为外观」", fontSize = 12.5.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1)
                        }
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                        FilterChip(selected = syncUi, onClick = { syncUi = !syncUi }, label = { Text("同步UI4图", fontSize = 11.sp) })
                        FilterChip(selected = syncConfig, onClick = { syncConfig = !syncConfig }, label = { Text("同步动作表", fontSize = 11.sp) })
                    }
                    Button(
                        enabled = target != null && source != null && !vm.isBusy,
                        onClick = { vm.swapAutocardPlayer(target!!, source!!, syncUi, syncConfig) },
                    ) { Text("✨ 替换", fontSize = 12.sp) }
                }
            }
        }

        OutlinedTextField(
            value = search,
            onValueChange = { search = it },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            singleLine = true,
            placeholder = { Text("搜索小小精灵名 / 稀有度（${players.size} 位）", fontSize = 12.5.sp) },
            leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
        )

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(filtered, key = { it.id }) { pl ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            ModeThumbBox(vm, "ac_player_head", pl.id, sizeDp = 52, allowCdnPull = false)
                            Column(Modifier.weight(1f)) {
                                Text("#${pl.id} ${pl.name}", fontWeight = FontWeight.Bold, fontSize = 14.sp, color = TextPrimary, maxLines = 1)
                                Text("${pl.rarity.ifBlank { "常规" }} · ${pl.res}", fontSize = 11.sp, color = AccentBlue)
                            }
                            FilledTonalButton(
                                onClick = { vm.openCharacterStickerPreview("player", pl.res, pl.name) },
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                            ) { Text("🎞️ 预览/GIF", fontSize = 11.5.sp) }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(modifier = Modifier.weight(1f), onClick = { target = pl }) { Text("设为目标", fontSize = 11.5.sp) }
                            Button(modifier = Modifier.weight(1f), onClick = { source = pl }) { Text("设为外观", fontSize = 11.5.sp) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AutocardCardsSubTab(vm: StudioViewModel, cards: List<ModesEngine.AutocardCardItem>) {
    var search by remember { mutableStateOf("") }
    var onlySkins by remember { mutableStateOf(false) }
    var target by remember { mutableStateOf<ModesEngine.AutocardCardItem?>(null) }
    var source by remember { mutableStateOf<ModesEngine.AutocardCardItem?>(null) }
    var customCardTarget by remember { mutableStateOf<ModesEngine.AutocardCardItem?>(null) }

    val cardPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        val tgt = customCardTarget
        customCardTarget = null
        if (uri != null && tgt != null) vm.injectAutocardCardUri(tgt, uri)
    }

    val filtered = remember(cards, search, onlySkins) {
        val q = search.trim().lowercase()
        cards.filter { c ->
            val okSk = !onlySkins || c.isSkin
            val okQ = q.isEmpty() || c.name.lowercase().contains(q) || c.cardRes.lowercase().contains(q) || c.rarity.lowercase().contains(q)
            okSk && okQ
        }
    }

    Column(Modifier.fillMaxSize()) {
        Surface(color = BgCard, tonalElevation = 4.dp) {
            Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (target != null) AccentBlue else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("被替换卡牌", fontSize = 10.sp, color = TextSec)
                            Text(target?.name ?: "点下方「设为目标」", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    Icon(Icons.Default.ArrowForward, null, tint = AccentBlue, modifier = Modifier.size(18.dp))
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (source != null) AccentTeal else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("换成此卡面", fontSize = 10.sp, color = TextSec)
                            Text(source?.name ?: "点下方「设为卡面」", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    FilterChip(
                        selected = onlySkins,
                        onClick = { onlySkins = !onlySkins },
                        label = { Text("仅看官方异画 (${cards.count { it.isSkin }})", fontSize = 11.5.sp) },
                    )
                    Button(
                        enabled = target != null && source != null && !vm.isBusy,
                        onClick = { vm.swapAutocardCard(target!!, source!!) },
                    ) { Text("✨ 零损互换卡面", fontSize = 12.sp) }
                }
            }
        }

        OutlinedTextField(
            value = search,
            onValueChange = { search = it },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            singleLine = true,
            placeholder = { Text("搜索卡牌名 / card_编号（共 ${cards.size} 张）", fontSize = 12.5.sp) },
            leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
        )

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(filtered, key = { it.cardRes }) { c ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, if (c.isSkin) AccentPurple.copy(alpha = 0.7f) else BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            ModeThumbBox(vm, "ac_card", c.cardRes, sizeDp = 54, allowCdnPull = false)
                            Column(Modifier.weight(1f)) {
                                Text(c.name, fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPrimary, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                Text(
                                    "${c.cardRes} · ${c.rarity}" + if (c.hasSpine) " · 传说动态" else "",
                                    fontSize = 11.sp,
                                    color = if (c.isSkin) AccentPurple else TextSec,
                                )
                            }
                            FilledTonalButton(
                                onClick = {
                                    customCardTarget = c
                                    cardPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                                },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            ) { Text("🖼️ 自制图", fontSize = 11.sp) }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(modifier = Modifier.weight(1f), onClick = { target = c }, contentPadding = PaddingValues(vertical = 4.dp)) { Text("设为目标", fontSize = 11.5.sp) }
                            Button(modifier = Modifier.weight(1f), onClick = { source = c }, contentPadding = PaddingValues(vertical = 4.dp)) { Text("设为卡面", fontSize = 11.5.sp) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AutocardRolesSubTab(vm: StudioViewModel, roles: List<ModesEngine.AutocardRoleItem>) {
    var search by remember { mutableStateOf("") }
    var target by remember { mutableStateOf<ModesEngine.AutocardRoleItem?>(null) }
    var source by remember { mutableStateOf<ModesEngine.AutocardRoleItem?>(null) }
    var syncCard by remember { mutableStateOf(true) }
    var syncHead by remember { mutableStateOf(true) }
    var imgPickTarget by remember { mutableStateOf<Pair<ModesEngine.AutocardRoleItem, Boolean>?>(null) }

    val roleImgPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        val tgt = imgPickTarget
        imgPickTarget = null
        if (uri != null && tgt != null) vm.injectAutocardRoleImageUri(tgt.first, tgt.second, uri)
    }

    val filtered = remember(roles, search) {
        val q = search.trim().lowercase()
        roles.filter { q.isEmpty() || it.name.lowercase().contains(q) || it.id.contains(q) || it.skillName.lowercase().contains(q) }
    }

    Column(Modifier.fillMaxSize()) {
        Surface(color = BgCard, tonalElevation = 4.dp) {
            Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (target != null) AccentBlue else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("被替换英雄", fontSize = 10.sp, color = TextSec)
                            Text(target?.name ?: "点下方「设为目标」", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1)
                        }
                    }
                    Icon(Icons.Default.ArrowForward, null, tint = AccentBlue, modifier = Modifier.size(18.dp))
                    Surface(Modifier.weight(1f), shape = RoundedCornerShape(10.dp), color = BgDeep, border = BorderStroke(1.dp, if (source != null) AccentTeal else BorderBlue)) {
                        Column(Modifier.padding(8.dp)) {
                            Text("换成此英雄", fontSize = 10.sp, color = TextSec)
                            Text(source?.name ?: "点下方「设为外观」", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = TextPrimary, maxLines = 1)
                        }
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        FilterChip(selected = syncCard, onClick = { syncCard = !syncCard }, label = { Text("同步卡面", fontSize = 11.sp) })
                        FilterChip(selected = syncHead, onClick = { syncHead = !syncHead }, label = { Text("同步头像", fontSize = 11.sp) })
                    }
                    Button(
                        enabled = target != null && source != null && target!!.hasSpine && source!!.hasSpine && !vm.isBusy,
                        onClick = { vm.swapAutocardRole(target!!, source!!, syncCard, syncHead) },
                    ) { Text("✨ 替换", fontSize = 12.sp) }
                }
            }
        }

        OutlinedTextField(
            value = search,
            onValueChange = { search = it },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            singleLine = true,
            placeholder = { Text("搜索英雄名 / 技能（共 ${roles.size} 位）", fontSize = 12.5.sp) },
            leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
        )

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(filtered, key = { it.id }) { rl ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, BorderBlue),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            ModeThumbBox(vm, if (rl.hasHead) "ac_role_head" else "ac_role_card", rl.id, sizeDp = 50, allowCdnPull = false)
                            Column(Modifier.weight(1f)) {
                                Text("#${rl.id} ${rl.name}", fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPrimary)
                                if (rl.skillName.isNotBlank()) Text("技能：${rl.skillName}", fontSize = 11.sp, color = AccentTeal, maxLines = 1)
                            }
                            if (rl.hasSpine) {
                                FilledTonalButton(
                                    onClick = { vm.openCharacterStickerPreview("role", rl.id, rl.name) },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                ) { Text("🎞️ 预览/GIF", fontSize = 11.sp) }
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            if (rl.hasSpine) {
                                OutlinedButton(modifier = Modifier.weight(1f), onClick = { target = rl }, contentPadding = PaddingValues(vertical = 4.dp)) { Text("设为目标", fontSize = 11.sp) }
                                Button(modifier = Modifier.weight(1f), onClick = { source = rl }, contentPadding = PaddingValues(vertical = 4.dp)) { Text("设为外观", fontSize = 11.sp) }
                            }
                            if (rl.hasCard) {
                                FilledTonalButton(
                                    onClick = {
                                        imgPickTarget = rl to false
                                        roleImgPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                                    },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                ) { Text("换卡面", fontSize = 11.sp) }
                            }
                            if (rl.hasHead) {
                                FilledTonalButton(
                                    onClick = {
                                        imgPickTarget = rl to true
                                        roleImgPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                                    },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                ) { Text("换头像", fontSize = 11.sp) }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun LittleHeroWorkshopSubTab(vm: StudioViewModel) {
    val dossier = vm.lhDossier
    if (dossier == null) {
        Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
            Button(onClick = { vm.ensureAutocardLoaded(force = true) }) { Text("📥 载入小小精灵全能档案") }
        }
        return
    }

    var section by remember { mutableIntStateOf(0) } // 0: 顶配DIY  1: UI4图  2: 大招影院  3: 73条试音室
    Column(Modifier.fillMaxSize()) {
        LazyRow(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            listOf("🔥 顶配DIY组装", "🖼️ UI 4图替换", "🎬 大招影院", "🔊 语音替换(73条)").forEachIndexed { idx, lbl ->
                item {
                    FilterChip(selected = section == idx, onClick = { section = idx }, label = { Text(lbl, fontSize = 11.5.sp) })
                }
            }
        }

        when (section) {
            0 -> LittleHeroTopDiySection(vm, dossier)
            1 -> LittleHeroUi4Section(vm, dossier)
            2 -> LittleHeroCinemaSection(vm, dossier)
            3 -> LittleHeroAudioSection(vm, dossier)
        }
    }
}

@Composable
private fun LittleHeroTopDiySection(vm: StudioViewModel, dossier: ModesEngine.LhDossierSnapshot) {
    val players = dossier.players.map { it.player }
    val shells = dossier.players.filter { it.isLegendShell }.map { it.player }.ifEmpty { players }
    val cvPlayers = dossier.players.filter { it.hasCv }.map { it.player }

    var target by remember(players) { mutableStateOf(players.firstOrNull()) }
    var model by remember(players) { mutableStateOf(players.firstOrNull()) }
    var shell by remember(shells) { mutableStateOf(shells.firstOrNull { it.id == "4" } ?: shells.firstOrNull()) }
    var cvSourceId by remember { mutableStateOf("4") }
    var videoClip by remember { mutableStateOf("") }
    var syncUi by remember { mutableStateOf(true) }
    var pickingRole by remember { mutableStateOf<String?>(null) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, AccentPurple.copy(alpha = 0.7f)),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("🔥 小小精灵顶配 DIY 组装台（布布种子也能变传说顶配！）", fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = TextPrimary)
                    Text(
                        "保留特效壳完整 Timeline 动作与大招特效，重连至任意外观模型并自动无损克隆 .skel 缺失动作，同时自动注册虚拟 CV 语音包与专属淘汰视频！",
                        fontSize = 11.5.sp, color = TextSec, lineHeight = 16.sp,
                    )

                    @Composable
                    fun slotRow(title: String, valText: String, onClick: () -> Unit) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(8.dp))
                                .background(BgDeep)
                                .clickable { onClick() }
                                .padding(horizontal = 10.dp, vertical = 10.dp),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(title, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = TextPrimary)
                            Text(valText, fontSize = 12.sp, color = AccentBlue)
                        }
                    }

                    slotRow("1. 生效目标（你拥有的小小精灵）", target?.let { "#${it.id} ${it.name}" } ?: "点击选择") { pickingRole = "target" }
                    slotRow("2. 外观骨骼模型", model?.let { "#${it.id} ${it.name}" } ?: "点击选择") { pickingRole = "model" }
                    slotRow("3. 传说/史诗特效母板壳", shell?.let { "#${it.id} ${it.name} (${it.rarity})" } ?: "点击选择") { pickingRole = "shell" }

                    Text("4. 挂载虚拟 CV 配音包：", fontSize = 12.sp, color = TextSec)
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        item {
                            FilterChip(selected = cvSourceId.isEmpty(), onClick = { cvSourceId = "" }, label = { Text("不挂配音", fontSize = 11.sp) })
                        }
                        items(cvPlayers, key = { it.id }) { cp ->
                            FilterChip(
                                selected = cvSourceId == cp.id,
                                onClick = { cvSourceId = cp.id },
                                label = { Text("#${cp.id} ${cp.name} CV", fontSize = 11.sp) },
                            )
                        }
                    }

                    Text("5. 绑定淘汰大招视频：", fontSize = 12.sp, color = TextSec)
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        item {
                            FilterChip(selected = videoClip.isEmpty(), onClick = { videoClip = "" }, label = { Text("跟随壳默认", fontSize = 11.sp) })
                        }
                        items(dossier.videos.filter { it.playerId.isNotEmpty() }, key = { it.clipName }) { v ->
                            FilterChip(
                                selected = videoClip == v.clipName,
                                onClick = { videoClip = v.clipName },
                                label = { Text(v.label.substringBefore(" ·"), fontSize = 11.sp) },
                            )
                        }
                    }

                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clickable { syncUi = !syncUi }) {
                        Checkbox(checked = syncUi, onCheckedChange = { syncUi = it })
                        Text("同步外观模型的 UI 4 图（立绘/条幅/图标/头像）", fontSize = 12.sp, color = TextSec)
                    }

                    Button(
                        modifier = Modifier.fillMaxWidth(),
                        enabled = target != null && model != null && shell != null && !vm.isBusy,
                        onClick = {
                            vm.applyLittleHeroDiy(target!!, model!!, shell!!, cvSourceId, videoClip, syncUi)
                        },
                    ) { Text("🚀 一键组装顶配并生效进游戏", fontSize = 13.sp) }
                }
            }
        }
    }

    pickingRole?.let { role ->
        val list = if (role == "shell") shells else players
        AlertDialog(
            onDismissRequest = { pickingRole = null },
            title = { Text(when (role) { "target" -> "选择生效目标"; "model" -> "选择外观骨骼"; else -> "选择特效母板壳" }, fontSize = 15.sp) },
            text = {
                LazyColumn(modifier = Modifier.heightIn(max = 320.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    items(list, key = { it.id }) { pl ->
                        Surface(
                            modifier = Modifier.fillMaxWidth().clickable {
                                when (role) {
                                    "target" -> target = pl
                                    "model" -> model = pl
                                    "shell" -> shell = pl
                                }
                                pickingRole = null
                            },
                            shape = RoundedCornerShape(8.dp),
                            color = BgDeep,
                        ) {
                            Row(Modifier.padding(10.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text("#${pl.id} ${pl.name}", fontSize = 13.sp, color = TextPrimary)
                                Text(pl.rarity, fontSize = 11.sp, color = AccentBlue)
                            }
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { pickingRole = null }) { Text("关闭") } },
        )
    }
}

@Composable
private fun LittleHeroUi4Section(vm: StudioViewModel, dossier: ModesEngine.LhDossierSnapshot) {
    val players = dossier.players.map { it.player }
    var selected by remember(players) { mutableStateOf(players.firstOrNull()) }
    var pendingSlot by remember { mutableStateOf<ModesTables.LhUiSlotSpec?>(null) }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        val pl = selected; val sl = pendingSlot
        pendingSlot = null
        if (uri != null && pl != null && sl != null) vm.injectLittleHeroUiSlotUri(pl, sl, uri)
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                items(players, key = { it.id }) { pl ->
                    FilterChip(
                        selected = selected?.id == pl.id,
                        onClick = { selected = pl },
                        label = { Text("#${pl.id} ${pl.name}", fontSize = 11.5.sp) },
                    )
                }
            }
        }
        selected?.let { pl ->
            items(ModesTables.LH_UI_SLOTS, key = { it.prefix }) { slot ->
                val previewKind = when (slot.prefix) {
                    "miniPet" -> "ac_player_art"
                    "miniPet_Bg" -> "ac_player_bg"
                    "minPet_item" -> "ac_player_item"
                    else -> "ac_player_head"
                }
                Card(colors = CardDefaults.cardColors(containerColor = BgCard), border = BorderStroke(1.dp, BorderBlue), shape = RoundedCornerShape(12.dp)) {
                    Row(Modifier.fillMaxWidth().padding(12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        ModeThumbBox(vm, previewKind, pl.id, sizeDp = 64, allowCdnPull = true)
                        Column(Modifier.weight(1f)) {
                            Text(slot.label, fontWeight = FontWeight.Bold, fontSize = 13.5.sp, color = TextPrimary)
                            Text("${slot.prefix}_${pl.id} · ${slot.width}×${slot.height}", fontSize = 11.sp, color = TextSec)
                        }
                        Button(
                            enabled = !vm.isBusy,
                            onClick = {
                                pendingSlot = slot
                                picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                            },
                        ) { Text("替换图片", fontSize = 11.5.sp) }
                    }
                }
            }
        }
    }
}

@Composable
private fun LittleHeroCinemaSection(vm: StudioViewModel, dossier: ModesEngine.LhDossierSnapshot) {
    val scope = rememberCoroutineScope()
    var playingVideo by remember { mutableStateOf<Pair<String, File>?>(null) }
    var replaceTarget by remember { mutableStateOf<String?>(null) }

    val mp4Picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val clip = replaceTarget
        replaceTarget = null
        if (uri != null && clip != null) vm.replaceAutocardVideoUri(clip, uri)
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        items(dossier.videos, key = { it.clipName }) { v ->
            Card(colors = CardDefaults.cardColors(containerColor = BgCard), border = BorderStroke(1.dp, if (v.isReplaced) AccentTeal else BorderBlue), shape = RoundedCornerShape(12.dp)) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(v.label, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = TextPrimary)
                            Text(v.clipName, fontSize = 11.sp, color = TextSec)
                        }
                        if (v.isReplaced) {
                            Text("已替换", fontSize = 11.sp, color = AccentEmerald, fontWeight = FontWeight.Bold)
                        }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilledTonalButton(
                            modifier = Modifier.weight(1f),
                            enabled = !vm.isBusy,
                            onClick = {
                                scope.launch {
                                    try {
                                        val file = vm.extractAutocardVideoFile(v.clipName)
                                        playingVideo = v.label to file
                                    } catch (e: Throwable) {
                                        vm.showSnack("加载视频失败：${e.message}")
                                    }
                                }
                            },
                        ) { Text("▶️ 播放预览", fontSize = 12.sp) }
                        Button(
                            modifier = Modifier.weight(1f),
                            enabled = !vm.isBusy,
                            onClick = {
                                replaceTarget = v.clipName
                                mp4Picker.launch(arrayOf("video/mp4", "video/*"))
                            },
                        ) { Text("📂 替换 MP4", fontSize = 12.sp) }
                    }
                }
            }
        }
    }

    playingVideo?.let { (title, file) ->
        SimpleMp4PreviewDialog(title = title, mp4File = file, onDismiss = { playingVideo = null })
    }
}

@Composable
private fun SimpleMp4PreviewDialog(title: String, mp4File: File, onDismiss: () -> Unit) {
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(
            modifier = Modifier.fillMaxWidth(0.94f),
            shape = RoundedCornerShape(16.dp),
            color = Color(0xFF0F172A),
        ) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    Text(title, fontWeight = FontWeight.Bold, fontSize = 14.5.sp, color = TextPrimary, modifier = Modifier.weight(1f), maxLines = 1)
                    IconButton(onClick = onDismiss) { Icon(Icons.Default.Close, null, tint = TextSec) }
                }
                var mpRef by remember { mutableStateOf<MediaPlayer?>(null) }
                DisposableEffect(mp4File.absolutePath) {
                    onDispose {
                        try { mpRef?.stop(); mpRef?.release() } catch (_: Throwable) {}
                        mpRef = null
                    }
                }
                Box(Modifier.fillMaxWidth().height(230.dp).clip(RoundedCornerShape(10.dp)).background(Color.Black)) {
                    AndroidView(
                        modifier = Modifier.fillMaxSize(),
                        factory = { ctx ->
                            TextureView(ctx).apply {
                                surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                                    override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
                                        try {
                                            val mp = MediaPlayer().apply {
                                                setDataSource(mp4File.absolutePath)
                                                setSurface(Surface(st))
                                                isLooping = true
                                                setOnPreparedListener { start() }
                                                prepareAsync()
                                            }
                                            mpRef = mp
                                        } catch (_: Throwable) {}
                                    }
                                    override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) {}
                                    override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean = true
                                    override fun onSurfaceTextureUpdated(st: SurfaceTexture) {}
                                }
                            }
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun LittleHeroAudioSection(vm: StudioViewModel, dossier: ModesEngine.LhDossierSnapshot) {
    var filterPid by remember { mutableStateOf("4") }
    var replaceClip by remember { mutableStateOf<ModesEngine.LhAudioClipItem?>(null) }

    val audioPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val clip = replaceClip
        replaceClip = null
        if (uri != null && clip != null) vm.replaceLittleHeroAudioUri(clip, uri)
    }

    val visible = remember(dossier.audioClips, filterPid) {
        dossier.audioClips.filter { it.playerId == filterPid }
    }

    Column(Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            listOf("4" to "蒂朵 #4", "13" to "阿克希亚 #13(含雷伊彩蛋)", "20" to "灵神SP #20").forEach { (pid, lbl) ->
                FilterChip(selected = filterPid == pid, onClick = { filterPid = pid }, label = { Text(lbl, fontSize = 11.sp) })
            }
        }
        Text(
            "支持手机直接选 .mp3 / .m4a / .wav / .ogg 任意音频，自动硬件解码并封装为 Unity 原生 PCM16 FSB5 写入！",
            fontSize = 11.sp, color = TextSec,
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
        )

        LazyColumn(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            items(visible, key = { "${it.bundleName}_${it.id}_${it.actualClipName}" }) { clip ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, if (clip.isEasterEgg) AccentAmber else if (clip.isReplaced) AccentTeal else BorderBlue),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Row(Modifier.fillMaxWidth().padding(10.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Text(
                                clip.triggerDesc.ifBlank { clip.actualClipName },
                                fontWeight = FontWeight.Bold, fontSize = 12.5.sp,
                                color = if (clip.isEasterEgg) AccentAmber else TextPrimary,
                            )
                            Text(clip.text, fontSize = 12.sp, color = TextSec, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            Text(
                                clip.actualClipName + if (clip.isReplaced) " · ✅已替换" else "",
                                fontSize = 10.5.sp,
                                color = if (clip.isReplaced) AccentEmerald else AccentBlue,
                            )
                        }
                        FilledTonalButton(
                            enabled = !vm.isBusy,
                            onClick = {
                                replaceClip = clip
                                audioPicker.launch(arrayOf("audio/*"))
                            },
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                        ) { Text("替换音频", fontSize = 11.5.sp) }
                    }
                }
            }
        }
    }
}
