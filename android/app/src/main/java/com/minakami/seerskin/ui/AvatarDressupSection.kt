package com.minakami.seerskin.ui

import android.net.Uri
import android.provider.OpenableColumns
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
import androidx.compose.foundation.text.KeyboardOptions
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.minakami.seerskin.core.AvatarDressupEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Android v2.0.0 Seer Avatar Dress-Up Studio UI:
 *  0) 👔 套装互换（482 套，支持 2026-12-31 新版 suit.bytes）
 *  1) 🛸 飞行坐骑（36 款 flyPetAni，1:1 骨架互换 + ASTC/RGBA32 相册换贴图）
 *  2) 🐾 跟随精灵（FollowPackage 5,841 只大地图跟随精灵 1:1 替换）
 *  3) 🤖 NoNo 外观（主界面大 NoNo / 场景跟随 / 形态 Spine / 芯片图标，换图 & 互换）
 */
@Composable
fun AvatarDressupSection(
    engine: AvatarDressupEngine,
    onLog: (String) -> Unit,
    onToast: (String, Boolean) -> Unit,
    initialSubTab: Int = 0,
    initialHighlightFlyId: String? = null,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var subTab by remember(initialSubTab, initialHighlightFlyId) {
        mutableIntStateOf(
            if (!initialHighlightFlyId.isNullOrBlank()) 1 else initialSubTab.coerceIn(0, 3)
        )
    }
    var snapshot by remember { mutableStateOf<AvatarDressupEngine.DressupSnapshot?>(null) }
    var loading by remember { mutableStateOf(false) }
    var busyMessage by remember { mutableStateOf<String?>(null) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var refreshKey by remember { mutableIntStateOf(0) }
    var showRestoreAllDialog by remember { mutableStateOf(false) }
    var activeExpanded by remember { mutableStateOf(true) }

    // Pending image replacement callback (shared by Fly Mount & NoNo GetContent launcher)
    var pendingImageTarget by remember { mutableStateOf<Pair<String, String>?>(null) } // ("fly"|"nono", targetIdOrKey)

    fun readUriBytesAndName(uri: Uri): Pair<ByteArray, String>? {
        val bytes = try {
            context.contentResolver.openInputStream(uri)?.use { it.readBytes() }
        } catch (_: Throwable) {
            null
        } ?: return null
        var displayName = "相册图片.png"
        try {
            context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0) {
                        c.getString(idx)?.takeIf { it.isNotBlank() }?.let { displayName = it }
                    }
                }
            }
        } catch (_: Throwable) {
        }
        return bytes to displayName
    }

    fun reloadSnapshot(forceRefresh: Boolean = false) {
        if (loading) return
        scope.launch {
            loading = true
            loadError = null
            try {
                val snap = withContext(Dispatchers.IO) {
                    engine.loadSnapshot(forceRefresh = forceRefresh, log = onLog)
                }
                snapshot = snap
                refreshKey++
            } catch (e: Throwable) {
                val msg = e.message ?: e.javaClass.simpleName
                loadError = msg
                onLog("[赛尔装扮] 加载失败：$msg")
            } finally {
                loading = false
            }
        }
    }

    fun runAction(title: String, block: () -> String) {
        if (busyMessage != null) return
        scope.launch {
            busyMessage = title
            try {
                val resultMsg = withContext(Dispatchers.IO) { block() }
                val snap = withContext(Dispatchers.IO) {
                    engine.loadSnapshot(forceRefresh = false, log = onLog)
                }
                snapshot = snap
                refreshKey++
                onToast(resultMsg, true)
            } catch (e: Throwable) {
                val errMsg = e.message ?: e.javaClass.simpleName
                onLog("[赛尔装扮] 操作失败：$errMsg")
                onToast(errMsg, false)
            } finally {
                busyMessage = null
            }
        }
    }

    val imagePickerLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.GetContent()
    ) { uri: Uri? ->
        val pending = pendingImageTarget
        pendingImageTarget = null
        if (uri == null || pending == null) return@rememberLauncherForActivityResult
        val (mode, targetKey) = pending
        runAction(if (mode == "fly") "正在编码 ASTC 并写入飞行坐骑贴图..." else "正在编码并写入 NoNo 外观贴图...") {
            val pair = readUriBytesAndName(uri)
                ?: throw IllegalStateException("无法读取所选图片，请换一张再试")
            if (mode == "fly") {
                val entry = engine.replaceFlyMountTexture(targetKey, pair.first, pair.second, onLog)
                "已替换 ${entry.label} 贴图，重开游戏生效！"
            } else {
                val entry = engine.replaceNonoTexture(targetKey, pair.first, pair.second, onLog)
                "已替换「${entry.label}」贴图，重开游戏生效！"
            }
        }
    }

    LaunchedEffect(engine) {
        reloadSnapshot(forceRefresh = false)
    }

    if (showRestoreAllDialog) {
        AlertDialog(
            onDismissRequest = { showRestoreAllDialog = false },
            title = { Text("一键还原全部赛尔装扮", fontWeight = FontWeight.Bold, fontSize = 16.sp) },
            text = {
                Text(
                    "将把所有已修改的套装、飞行坐骑、大地图跟随精灵及 NoNo 外观 100% 字节级恢复为官方原包，确认继续？",
                    fontSize = 13.sp,
                    color = TextSec,
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        showRestoreAllDialog = false
                        runAction("正在字节级还原全部装扮...") {
                            val cnt = engine.restoreAll(onLog)
                            "已还原全部 $cnt 条赛尔装扮修改，重开游戏生效！"
                        }
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = AccentDanger),
                ) {
                    Text("确认全部还原")
                }
            },
            dismissButton = {
                TextButton(onClick = { showRestoreAllDialog = false }) { Text("取消") }
            },
        )
    }

    Column(modifier = Modifier.fillMaxSize()) {
        // Busy progress bar
        if (busyMessage != null) {
            Surface(
                color = BgAccentPill,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(16.dp),
                        strokeWidth = 2.dp,
                        color = AccentBlue,
                    )
                    Text(
                        busyMessage.orEmpty(),
                        fontSize = 12.5.sp,
                        color = TextAccentPill,
                        fontWeight = FontWeight.Medium,
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }

        // 4 Sub-Tab Pills
        val subTabs = remember(snapshot) {
            val s = snapshot
            listOf(
                0 to "👔 套装互换${if (s != null) " (${s.suits.size})" else ""}",
                1 to "🛸 飞行坐骑${if (s != null) " (${s.flyMounts.size})" else ""}",
                2 to "🐾 跟随精灵${if (s != null && s.followTotalCount > 0) " (${s.followTotalCount})" else ""}",
                3 to "🤖 NoNo 外观${if (s != null) " (${s.nonoTargets.size})" else ""}",
            )
        }
        LazyRow(
            modifier = Modifier
                .fillMaxWidth()
                .background(BgElev)
                .padding(horizontal = 10.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            items(subTabs) { (idx, label) ->
                FilterChip(
                    selected = subTab == idx,
                    onClick = { subTab = idx },
                    label = {
                        Text(
                            label,
                            fontSize = 12.5.sp,
                            fontWeight = if (subTab == idx) FontWeight.Bold else FontWeight.Normal,
                        )
                    },
                )
            }
            item {
                IconButton(
                    onClick = { reloadSnapshot(forceRefresh = true) },
                    enabled = !loading && busyMessage == null,
                    modifier = Modifier.size(34.dp),
                ) {
                    Icon(
                        Icons.Default.Refresh,
                        contentDescription = "刷新装扮目录",
                        tint = TextSec,
                        modifier = Modifier.size(18.dp),
                    )
                }
            }
        }

        // Loading / Error States
        val snap = snapshot
        if (snap == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                    modifier = Modifier.padding(24.dp),
                ) {
                    if (loading) {
                        CircularProgressIndicator(modifier = Modifier.size(32.dp), color = AccentBlue)
                        Text("正在解析套装表、飞行坐骑、跟随精灵与 NoNo 目录...", color = TextSec, fontSize = 13.sp)
                    } else {
                        Icon(Icons.Default.ErrorOutline, null, tint = AccentAmber, modifier = Modifier.size(34.dp))
                        Text(
                            loadError ?: "尚未加载赛尔本体装扮目录",
                            color = TextSec,
                            fontSize = 13.sp,
                        )
                        FilledTonalButton(onClick = { reloadSnapshot(forceRefresh = true) }) {
                            Text("重新加载")
                        }
                    }
                }
            }
            return
        }

        // Top Active Entries Banner
        if (snap.activeEntries.isNotEmpty()) {
            ActiveDressupBanner(
                entries = snap.activeEntries,
                expanded = activeExpanded,
                busy = busyMessage != null,
                onToggleExpand = { activeExpanded = !activeExpanded },
                onRestoreEntry = { restoreId, title ->
                    runAction("正在还原 $title...") {
                        val ok = engine.restoreEntry(restoreId, onLog)
                        if (ok) "已还原「$title」，重开游戏生效！" else "未找到对应的修改记录"
                    }
                },
                onRestoreAllClick = { showRestoreAllDialog = true },
            )
        }

        // Main Sub-Tab Body
        when (subTab) {
            0 -> SuitsSwapSubTab(
                engine = engine,
                suits = snap.suits,
                refreshKey = refreshKey,
                busy = busyMessage != null,
                onSwapSuit = { tgt, src ->
                    runAction("正在整套替换「${tgt.name}」←「${src.name}」...") {
                        val r = engine.swapSuit(tgt.suitId, src.suitId, onLog)
                        "已将「${r.targetSuitName}」换成「${r.sourceSuitName}」（对齐替换 ${r.appliedCount}/${r.matchedCount} 个部位），重开游戏生效！"
                    }
                },
                onRestoreSuit = { suit ->
                    runAction("正在还原套装「${suit.name}」...") {
                        val groupOk = engine.restoreEntry("suit:${suit.suitId}", onLog)
                        if (!groupOk) {
                            var cnt = 0
                            for (p in suit.parts) {
                                if (p.modified && engine.restoreEntry("cloth_part:${p.clothId}", onLog)) cnt++
                            }
                            if (cnt == 0) throw IllegalStateException("该套装当前无生效修改")
                        }
                        "已还原套装「${suit.name}」，重开游戏生效！"
                    }
                },
            )
            1 -> FlyMountsSubTab(
                engine = engine,
                mounts = snap.flyMounts,
                highlightFlyId = initialHighlightFlyId,
                refreshKey = refreshKey,
                busy = busyMessage != null,
                onSwapMount = { tgt, src ->
                    runAction("正在替换飞行坐骑「${tgt.name}」←「${src.name}」...") {
                        engine.swapFlyMount(tgt.id, src.id, onLog)
                        "已将飞行坐骑「${tgt.name}」换成「${src.name}」，重开游戏生效！"
                    }
                },
                onPickTexture = { mount ->
                    pendingImageTarget = "fly" to mount.id
                    imagePickerLauncher.launch("image/*")
                },
                onRestoreMount = { mount ->
                    runAction("正在还原飞行坐骑「${mount.name}」...") {
                        engine.restoreEntry(mount.entryId.ifBlank { "fly_mount:${mount.id}" }, onLog)
                        "已还原飞行坐骑「${mount.name}」，重开游戏生效！"
                    }
                },
            )
            2 -> FollowPetsSubTab(
                engine = engine,
                totalCount = snap.followTotalCount,
                cachedCount = snap.followCachedCount,
                modifiedItems = snap.followModifiedItems,
                refreshKey = refreshKey,
                busy = busyMessage != null,
                onSwapFollow = { tgtPid, srcPid ->
                    runAction("正在替换大地图跟随精灵 #$tgtPid ← #$srcPid...") {
                        val e = engine.swapFollowPet(tgtPid, srcPid, onLog)
                        "已完成：${e.label} ${e.sourceDesc}，重开游戏生效！"
                    }
                },
                onRestoreFollow = { item ->
                    runAction("正在还原跟随精灵 #${item.pid}...") {
                        engine.restoreEntry(item.entryId.ifBlank { "follow_pet:${item.pid}" }, onLog)
                        "已还原跟随精灵 ${item.name} (#${item.pid})，重开游戏生效！"
                    }
                },
            )
            else -> NonoAppearanceSubTab(
                engine = engine,
                targets = snap.nonoTargets,
                refreshKey = refreshKey,
                busy = busyMessage != null,
                onPickTexture = { item ->
                    pendingImageTarget = "nono" to item.targetKey
                    imagePickerLauncher.launch("image/*")
                },
                onSwapNono = { tgt, src ->
                    runAction("正在替换 NoNo「${tgt.name}」←「${src.name}」...") {
                        engine.swapNonoAppearance(tgt.targetKey, src.targetKey, onLog)
                        "已将「${tgt.name}」换成「${src.name}」，重开游戏生效！"
                    }
                },
                onRestoreNono = { item ->
                    runAction("正在还原「${item.name}」...") {
                        engine.restoreEntry(item.entryId.ifBlank { "nono:${item.targetKey}" }, onLog)
                        "已还原「${item.name}」，重开游戏生效！"
                    }
                },
            )
        }
    }
}

// =========================================================================
// Shared Preview Thumbnail & Active Entries Banner
// =========================================================================
@Composable
private fun DressupPreviewThumb(
    engine: AvatarDressupEngine,
    kind: String,
    itemId: String,
    refreshKey: Int,
    modifier: Modifier,
) {
    var bmp by remember(kind, itemId, refreshKey) { mutableStateOf(engine.peekPreviewBitmap(kind, itemId)) }
    LaunchedEffect(kind, itemId, refreshKey) {
        if (bmp == null || bmp?.isRecycled == true) {
            bmp = withContext(Dispatchers.IO) { engine.getPreviewBitmap(kind, itemId, allowCdnPull = false) }
        }
    }
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(10.dp))
            .background(BgElev)
            .border(1.dp, BorderBlue, RoundedCornerShape(10.dp)),
        contentAlignment = Alignment.Center,
    ) {
        val b = bmp
        if (b != null && !b.isRecycled) {
            Image(
                bitmap = b.asImageBitmap(),
                contentDescription = itemId,
                contentScale = ContentScale.Fit,
                modifier = Modifier
                    .fillMaxSize()
                    .padding(3.dp),
            )
        } else {
            Icon(
                Icons.Default.Checkroom,
                contentDescription = null,
                tint = TextSec.copy(alpha = 0.45f),
                modifier = Modifier.size(22.dp),
            )
        }
    }
}

private data class ActiveDisplayRow(
    val restoreId: String,
    val badge: String,
    val title: String,
    val desc: String,
)

@Composable
private fun ActiveDressupBanner(
    entries: List<AvatarDressupEngine.DressupActiveEntry>,
    expanded: Boolean,
    busy: Boolean,
    onToggleExpand: () -> Unit,
    onRestoreEntry: (String, String) -> Unit,
    onRestoreAllClick: () -> Unit,
) {
    val rows = remember(entries) {
        val out = ArrayList<ActiveDisplayRow>()
        val suitGroups = LinkedHashMap<String, MutableList<AvatarDressupEngine.DressupActiveEntry>>()
        for (e in entries) {
            if (e.groupId.startsWith("suit:")) {
                suitGroups.getOrPut(e.groupId) { ArrayList() }.add(e)
            } else {
                val badge = when (e.kind) {
                    "fly_swap", "fly_tex" -> "🛸 坐骑"
                    "follow_swap" -> "🐾 跟随"
                    "nono_tex", "nono_swap" -> "🤖 NoNo"
                    else -> "👔 部件"
                }
                out.add(ActiveDisplayRow(e.id, badge, e.label, e.sourceDesc))
            }
        }
        for ((gid, list) in suitGroups) {
            val sid = gid.removePrefix("suit:")
            out.add(
                0,
                ActiveDisplayRow(
                    restoreId = gid,
                    badge = "👔 套装",
                    title = "套装 #$sid（共 ${list.size} 个部位生效）",
                    desc = list.joinToString(" · ") { it.label.substringBefore(" (#") }.take(64),
                )
            )
        }
        out
    }

    Card(
        colors = CardDefaults.cardColors(containerColor = BgCard),
        border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.6f)),
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 8.dp),
    ) {
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { onToggleExpand() },
            ) {
                Icon(Icons.Default.AutoAwesome, null, tint = AccentTeal, modifier = Modifier.size(16.dp))
                Text(
                    "已生效装扮 (${rows.size} 组 / ${entries.size} 项)",
                    fontWeight = FontWeight.Bold,
                    fontSize = 13.sp,
                    color = AccentTeal,
                    modifier = Modifier.weight(1f),
                )
                OutlinedButton(
                    onClick = onRestoreAllClick,
                    enabled = !busy,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 0.dp),
                    border = BorderStroke(1.dp, AccentDanger.copy(alpha = 0.7f)),
                    modifier = Modifier.height(28.dp),
                ) {
                    Text("一键还原全部装扮", fontSize = 11.sp, color = AccentDanger)
                }
                Icon(
                    if (expanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore,
                    contentDescription = null,
                    tint = TextSec,
                    modifier = Modifier.size(18.dp),
                )
            }
            if (expanded) {
                Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                    rows.take(8).forEach { row ->
                        Surface(
                            color = BgElev,
                            shape = RoundedCornerShape(8.dp),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Text(row.badge, fontSize = 11.sp, color = AccentBlue, fontWeight = FontWeight.SemiBold)
                                Column(Modifier.weight(1f)) {
                                    Text(
                                        row.title,
                                        fontSize = 12.sp,
                                        fontWeight = FontWeight.SemiBold,
                                        color = TextPrimary,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                    Text(
                                        row.desc,
                                        fontSize = 11.sp,
                                        color = TextSec,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                                TextButton(
                                    onClick = { onRestoreEntry(row.restoreId, row.title) },
                                    enabled = !busy,
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                                    modifier = Modifier.height(28.dp),
                                ) {
                                    Text("还原", fontSize = 11.5.sp, color = AccentRose)
                                }
                            }
                        }
                    }
                    if (rows.size > 8) {
                        Text(
                            "……共 ${rows.size} 组生效，可点右上角「一键还原全部装扮」全部恢复",
                            fontSize = 11.sp,
                            color = TextSec,
                        )
                    }
                }
            }
        }
    }
}

// =========================================================================
// Sub-Tab 0: Suits Swap (482 Suits)
// =========================================================================
@Composable
private fun SuitsSwapSubTab(
    engine: AvatarDressupEngine,
    suits: List<AvatarDressupEngine.SuitItem>,
    refreshKey: Int,
    busy: Boolean,
    onSwapSuit: (AvatarDressupEngine.SuitItem, AvatarDressupEngine.SuitItem) -> Unit,
    onRestoreSuit: (AvatarDressupEngine.SuitItem) -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var filterMode by remember { mutableStateOf("all") } // all | cached | modified
    var selectedTarget by remember { mutableStateOf<AvatarDressupEngine.SuitItem?>(null) }
    var visibleLimit by remember { mutableIntStateOf(60) }

    val filtered = remember(suits, query, filterMode) {
        val q = query.trim().lowercase()
        suits.filter { s ->
            val fOk = when (filterMode) {
                "cached" -> s.anyCached
                "modified" -> s.modified
                else -> true
            }
            if (!fOk) return@filter false
            if (q.isEmpty()) return@filter true
            q in s.suitId.toString() ||
                q in s.name.lowercase() ||
                q in s.desc.lowercase() ||
                s.parts.any { q in it.name.lowercase() || q in it.clothId.toString() }
        }
    }
    val modCnt = remember(suits) { suits.count { it.modified } }
    val cachedCnt = remember(suits) { suits.count { it.anyCached } }
    val pageItems = remember(filtered, visibleLimit) { filtered.take(visibleLimit) }
    val rows = remember(pageItems) { pageItems.chunked(2) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (selectedTarget != null) AccentAmber else BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    // Two-step guidance banner
                    val tgt = selectedTarget
                    if (tgt == null) {
                        Text(
                            "👔 两步整套换装：① 点你当前穿的套装「🎯 选中目标」→ ② 点想要换成的套装「✨ 换成它」（自动按头/眼/手/腰/脚/翅膀部位 1:1 对齐，支持未缓存自动云端拉取）",
                            fontSize = 12.sp,
                            color = TextSec,
                        )
                    } else {
                        Surface(
                            color = AccentAmber.copy(alpha = 0.14f),
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, AccentAmber.copy(alpha = 0.6f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Text(
                                        "🎯 已选中目标套装：${tgt.name} (#${tgt.suitId})",
                                        fontSize = 12.5.sp,
                                        fontWeight = FontWeight.Bold,
                                        color = AccentAmber,
                                    )
                                    Text(
                                        "现在点击下方任意其他套装的「✨ 换成它」即可完成整套互换！",
                                        fontSize = 11.5.sp,
                                        color = TextPrimary,
                                    )
                                }
                                TextButton(
                                    onClick = { selectedTarget = null },
                                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                                ) {
                                    Text("取消", fontSize = 12.sp, color = AccentRose)
                                }
                            }
                        }
                    }

                    OutlinedTextField(
                        value = query,
                        onValueChange = {
                            query = it
                            visibleLimit = 60
                        },
                        placeholder = { Text("搜套装名 / ID / 部件名（如 银翼 / 典狱官 / 皇帝）...", fontSize = 12.5.sp) },
                        leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
                        trailingIcon = {
                            if (query.isNotEmpty()) {
                                IconButton(onClick = { query = "" }) {
                                    Icon(Icons.Default.Close, null, modifier = Modifier.size(16.dp))
                                }
                            }
                        },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )

                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        FilterChip(
                            selected = filterMode == "all",
                            onClick = { filterMode = "all"; visibleLimit = 60 },
                            label = { Text("全部 (${suits.size})", fontSize = 11.5.sp) },
                        )
                        FilterChip(
                            selected = filterMode == "cached",
                            onClick = { filterMode = "cached"; visibleLimit = 60 },
                            label = { Text("已缓存 ($cachedCnt)", fontSize = 11.5.sp) },
                        )
                        FilterChip(
                            selected = filterMode == "modified",
                            onClick = { filterMode = "modified"; visibleLimit = 60 },
                            label = { Text("已改 ($modCnt)", fontSize = 11.5.sp) },
                        )
                    }
                }
            }
        }

        if (rows.isEmpty()) {
            item {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .padding(vertical = 32.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text("没有匹配条件的套装", color = TextSec, fontSize = 13.sp)
                }
            }
        } else {
            items(rows, key = { row -> row.joinToString("_") { it.suitId.toString() } }) { pair ->
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    for (suit in pair) {
                        val isTarget = selectedTarget?.suitId == suit.suitId
                        SuitGridCard(
                            engine = engine,
                            suit = suit,
                            isSelectedTarget = isTarget,
                            hasTargetSelected = selectedTarget != null,
                            refreshKey = refreshKey,
                            busy = busy,
                            modifier = Modifier.weight(1f),
                            onSelectTarget = {
                                selectedTarget = if (isTarget) null else suit
                            },
                            onApplyAsSource = {
                                val tgt = selectedTarget
                                if (tgt != null && tgt.suitId != suit.suitId) {
                                    onSwapSuit(tgt, suit)
                                    selectedTarget = null
                                }
                            },
                            onRestore = { onRestoreSuit(suit) },
                        )
                    }
                    if (pair.size == 1) {
                        Spacer(Modifier.weight(1f))
                    }
                }
            }

            if (filtered.size > visibleLimit) {
                item {
                    OutlinedButton(
                        onClick = { visibleLimit += 60 },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("加载更多套装（已显示 ${pageItems.size} / ${filtered.size}）", fontSize = 12.5.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun SuitGridCard(
    engine: AvatarDressupEngine,
    suit: AvatarDressupEngine.SuitItem,
    isSelectedTarget: Boolean,
    hasTargetSelected: Boolean,
    refreshKey: Int,
    busy: Boolean,
    modifier: Modifier,
    onSelectTarget: () -> Unit,
    onApplyAsSource: () -> Unit,
    onRestore: () -> Unit,
) {
    val borderColor = when {
        isSelectedTarget -> AccentAmber
        suit.modified -> AccentTeal
        else -> BorderBlue
    }
    Card(
        colors = CardDefaults.cardColors(containerColor = BgCard),
        border = BorderStroke(if (isSelectedTarget) 1.8.dp else 1.dp, borderColor),
        shape = RoundedCornerShape(12.dp),
        modifier = modifier,
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                DressupPreviewThumb(
                    engine = engine,
                    kind = "suit_icon",
                    itemId = suit.suitId.toString(),
                    refreshKey = refreshKey,
                    modifier = Modifier.size(52.dp),
                )
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(
                        suit.name.ifBlank { "套装 #${suit.suitId}" },
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.sp,
                        color = TextPrimary,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        "#${suit.suitId} · ${suit.swfPartsCount}部件",
                        fontSize = 11.sp,
                        color = TextSec,
                    )
                }
            }

            // Parts tags summary
            val partsLine = remember(suit.parts) {
                suit.parts.map { it.partLabel }.distinct().joinToString(" / ")
            }
            if (partsLine.isNotEmpty()) {
                Text(
                    partsLine,
                    fontSize = 10.5.sp,
                    color = TextSec,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            // Status pill
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                if (suit.modified) {
                    Text(
                        "✨ 已替换 ${suit.modifiedPartsCount} 件",
                        fontSize = 10.5.sp,
                        color = AccentTeal,
                        fontWeight = FontWeight.SemiBold,
                    )
                } else {
                    Text(
                        if (suit.cached) "已全缓存" else if (suit.anyCached) "部分缓存 (${suit.cachedPartsCount}/${suit.swfPartsCount})" else "云端按需拉取",
                        fontSize = 10.5.sp,
                        color = if (suit.cached) AccentEmerald else TextSec,
                    )
                }
            }

            // Action Buttons
            if (hasTargetSelected && !isSelectedTarget) {
                Button(
                    onClick = onApplyAsSource,
                    enabled = !busy && suit.swfPartsCount > 0,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = AccentTeal),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(32.dp),
                ) {
                    Text("✨ 换成它", fontSize = 12.sp, fontWeight = FontWeight.Bold)
                }
            } else {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    FilledTonalButton(
                        onClick = onSelectTarget,
                        enabled = !busy && suit.swfPartsCount > 0,
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                        modifier = Modifier
                            .weight(1f)
                            .height(32.dp),
                    ) {
                        Text(
                            if (isSelectedTarget) "✓ 已选目标" else "🎯 选中目标",
                            fontSize = 11.5.sp,
                            fontWeight = if (isSelectedTarget) FontWeight.Bold else FontWeight.Medium,
                        )
                    }
                    if (suit.modified) {
                        TextButton(
                            onClick = onRestore,
                            enabled = !busy,
                            contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                            modifier = Modifier.height(32.dp),
                        ) {
                            Text("还原", fontSize = 11.sp, color = AccentRose)
                        }
                    }
                }
            }
        }
    }
}

// =========================================================================
// Sub-Tab 1: Fly Mounts (36 Mounts: 1:1 Swap + ASTC Custom Texture Replace)
// =========================================================================
@Composable
private fun FlyMountsSubTab(
    engine: AvatarDressupEngine,
    mounts: List<AvatarDressupEngine.FlyMountItem>,
    highlightFlyId: String?,
    refreshKey: Int,
    busy: Boolean,
    onSwapMount: (AvatarDressupEngine.FlyMountItem, AvatarDressupEngine.FlyMountItem) -> Unit,
    onPickTexture: (AvatarDressupEngine.FlyMountItem) -> Unit,
    onRestoreMount: (AvatarDressupEngine.FlyMountItem) -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var selectedTarget by remember { mutableStateOf<AvatarDressupEngine.FlyMountItem?>(null) }
    var highlightConsumed by remember(highlightFlyId) { mutableStateOf(false) }

    LaunchedEffect(highlightFlyId, mounts) {
        if (!highlightConsumed && !highlightFlyId.isNullOrBlank() && mounts.isNotEmpty()) {
            mounts.firstOrNull { it.id == highlightFlyId }?.let {
                selectedTarget = it
                highlightConsumed = true
            }
        }
    }

    val filtered = remember(mounts, query, highlightFlyId) {
        val q = query.trim().lowercase()
        val list = mounts.filter { m ->
            q.isEmpty() || q in m.id.lowercase() || q in m.name.lowercase() || q in m.bundleName.lowercase()
        }
        if (!highlightFlyId.isNullOrBlank()) {
            list.sortedByDescending { it.id == highlightFlyId }
        } else {
            list
        }
    }
    val rows = remember(filtered) { filtered.chunked(2) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (selectedTarget != null) AccentAmber else BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    val tgt = selectedTarget
                    if (tgt == null) {
                        Text(
                            "🛸 飞行坐骑换肤 & ASTC 改图：支持 36 款坐骑「🎯 选中目标 → ✨ 换成它」1:1 骨架整换，或点「🎨 换贴图」从相册选图自动以原格式（ASTC_5x5 / RGBA32）无损写回！",
                            fontSize = 12.sp,
                            color = TextSec,
                        )
                    } else {
                        Surface(
                            color = AccentAmber.copy(alpha = 0.14f),
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, AccentAmber.copy(alpha = 0.6f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Text(
                                        "🎯 已选中目标坐骑：${tgt.name} (#${tgt.id})",
                                        fontSize = 12.5.sp,
                                        fontWeight = FontWeight.Bold,
                                        color = AccentAmber,
                                    )
                                    Text(
                                        "点击下方任意其他坐骑的「✨ 换成它」即可 1:1 替换骨架与图集！",
                                        fontSize = 11.5.sp,
                                        color = TextPrimary,
                                    )
                                }
                                TextButton(onClick = { selectedTarget = null }) {
                                    Text("取消", fontSize = 12.sp, color = AccentRose)
                                }
                            }
                        }
                    }

                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        placeholder = { Text("搜坐骑名或编号（如 1300067 / 飞行坐骑）...", fontSize = 12.5.sp) },
                        leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
                        trailingIcon = {
                            if (query.isNotEmpty()) {
                                IconButton(onClick = { query = "" }) {
                                    Icon(Icons.Default.Close, null, modifier = Modifier.size(16.dp))
                                }
                            }
                        },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }

        items(rows, key = { pair -> pair.joinToString("_") { it.id } }) { pair ->
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                for (mount in pair) {
                    val isTarget = selectedTarget?.id == mount.id
                    val isHighlighted = !highlightFlyId.isNullOrBlank() && mount.id == highlightFlyId
                    FlyMountGridCard(
                        engine = engine,
                        mount = mount,
                        isSelectedTarget = isTarget,
                        isHighlighted = isHighlighted,
                        hasTargetSelected = selectedTarget != null,
                        refreshKey = refreshKey,
                        busy = busy,
                        modifier = Modifier.weight(1f),
                        onSelectTarget = { selectedTarget = if (isTarget) null else mount },
                        onApplyAsSource = {
                            val tgt = selectedTarget
                            if (tgt != null && tgt.id != mount.id) {
                                onSwapMount(tgt, mount)
                                selectedTarget = null
                            }
                        },
                        onPickTexture = { onPickTexture(mount) },
                        onRestore = { onRestoreMount(mount) },
                    )
                }
                if (pair.size == 1) {
                    Spacer(Modifier.weight(1f))
                }
            }
        }
    }
}

@Composable
private fun FlyMountGridCard(
    engine: AvatarDressupEngine,
    mount: AvatarDressupEngine.FlyMountItem,
    isSelectedTarget: Boolean,
    isHighlighted: Boolean,
    hasTargetSelected: Boolean,
    refreshKey: Int,
    busy: Boolean,
    modifier: Modifier,
    onSelectTarget: () -> Unit,
    onApplyAsSource: () -> Unit,
    onPickTexture: () -> Unit,
    onRestore: () -> Unit,
) {
    val borderColor = when {
        isSelectedTarget -> AccentAmber
        mount.modified -> AccentTeal
        isHighlighted -> AccentPurple
        else -> BorderBlue
    }
    Card(
        colors = CardDefaults.cardColors(containerColor = BgCard),
        border = BorderStroke(if (isSelectedTarget || isHighlighted) 1.8.dp else 1.dp, borderColor),
        shape = RoundedCornerShape(12.dp),
        modifier = modifier,
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                DressupPreviewThumb(
                    engine = engine,
                    kind = "fly_icon",
                    itemId = mount.id,
                    refreshKey = refreshKey,
                    modifier = Modifier.size(54.dp),
                )
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(
                        mount.name,
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.sp,
                        color = TextPrimary,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        "#${mount.id} · ${mount.fsize / 1024} KB",
                        fontSize = 11.sp,
                        color = TextSec,
                    )
                }
            }

            if (mount.modified) {
                Text(
                    "✨ ${mount.modDesc}",
                    fontSize = 10.5.sp,
                    color = AccentTeal,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            } else {
                Text(
                    if (mount.cached) "本地已缓存" else "未缓存（换肤时自动拉取）",
                    fontSize = 10.5.sp,
                    color = if (mount.cached) AccentEmerald else TextSec,
                )
            }

            if (hasTargetSelected && !isSelectedTarget) {
                Button(
                    onClick = onApplyAsSource,
                    enabled = !busy,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = AccentTeal),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(31.dp),
                ) {
                    Text("✨ 换成它", fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                }
            } else {
                FilledTonalButton(
                    onClick = onSelectTarget,
                    enabled = !busy,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(31.dp),
                ) {
                    Text(
                        if (isSelectedTarget) "✓ 已选目标" else "🎯 选中目标",
                        fontSize = 11.5.sp,
                        fontWeight = if (isSelectedTarget) FontWeight.Bold else FontWeight.Medium,
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                OutlinedButton(
                    onClick = onPickTexture,
                    enabled = !busy,
                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                    modifier = Modifier
                        .weight(1f)
                        .height(30.dp),
                ) {
                    Text("🎨 换贴图", fontSize = 11.sp)
                }
                if (mount.modified) {
                    TextButton(
                        onClick = onRestore,
                        enabled = !busy,
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                        modifier = Modifier.height(30.dp),
                    ) {
                        Text("还原", fontSize = 11.sp, color = AccentRose)
                    }
                }
            }
        }
    }
}

// =========================================================================
// Sub-Tab 2: Follow Pets (FollowPackage, 5,841 Pets)
// =========================================================================
@Composable
private fun FollowPetsSubTab(
    engine: AvatarDressupEngine,
    totalCount: Int,
    cachedCount: Int,
    modifiedItems: List<AvatarDressupEngine.FollowPetItem>,
    refreshKey: Int,
    busy: Boolean,
    onSwapFollow: (String, String) -> Unit,
    onRestoreFollow: (AvatarDressupEngine.FollowPetItem) -> Unit,
) {
    var targetPid by remember { mutableStateOf("") }
    var sourcePid by remember { mutableStateOf("") }
    var searchQuery by remember { mutableStateOf("") }
    var searchResults by remember { mutableStateOf<List<AvatarDressupEngine.FollowPetItem>>(emptyList()) }
    var searching by remember { mutableStateOf(false) }

    LaunchedEffect(searchQuery, refreshKey) {
        searching = true
        searchResults = withContext(Dispatchers.IO) {
            runCatching { engine.searchFollowPets(searchQuery, limit = 50) }.getOrDefault(emptyList())
        }
        searching = false
    }

    val targetName = remember(targetPid, refreshKey) {
        if (targetPid.isNotBlank() && targetPid.all(Char::isDigit)) engine.getFollowPetName(targetPid) else ""
    }
    val sourceName = remember(sourcePid, refreshKey) {
        if (sourcePid.isNotBlank() && sourcePid.all(Char::isDigit)) engine.getFollowPetName(sourcePid) else ""
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        // Two-input 1:1 replace card
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            "🐾 大地图跟随精灵 1:1 替换",
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp,
                            color = TextPrimary,
                        )
                        Text(
                            "共 $totalCount 只 · 已缓存 $cachedCount",
                            fontSize = 11.5.sp,
                            color = TextSec,
                        )
                    }
                    Text(
                        "输入你当前带上场跟随的精灵 ID（目标）和想要变成的精灵 ID（来源），自动重定位 FollowPackage 并重命名 CAB 防止同屏冲突！",
                        fontSize = 12.sp,
                        color = TextSec,
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                            OutlinedTextField(
                                value = targetPid,
                                onValueChange = { targetPid = it.filter(Char::isDigit) },
                                label = { Text("当前跟随 ID（目标）", fontSize = 11.5.sp) },
                                placeholder = { Text("如 4422", fontSize = 12.sp) },
                                singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                modifier = Modifier.fillMaxWidth(),
                            )
                            if (targetName.isNotEmpty()) {
                                Text("目标：$targetName", fontSize = 11.sp, color = AccentAmber, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                        }

                        IconButton(
                            onClick = {
                                val tmp = targetPid
                                targetPid = sourcePid
                                sourcePid = tmp
                            },
                            modifier = Modifier.padding(top = 8.dp),
                        ) {
                            Icon(Icons.Default.SwapHoriz, contentDescription = "对调目标与来源", tint = AccentBlue)
                        }

                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                            OutlinedTextField(
                                value = sourcePid,
                                onValueChange = { sourcePid = it.filter(Char::isDigit) },
                                label = { Text("想换成 ID（来源）", fontSize = 11.5.sp) },
                                placeholder = { Text("如 1400871", fontSize = 12.sp) },
                                singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                modifier = Modifier.fillMaxWidth(),
                            )
                            if (sourceName.isNotEmpty()) {
                                Text("来源：$sourceName", fontSize = 11.sp, color = AccentTeal, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    }

                    Button(
                        onClick = { onSwapFollow(targetPid.trim(), sourcePid.trim()) },
                        enabled = !busy && targetPid.isNotBlank() && sourcePid.isNotBlank() && targetPid != sourcePid,
                        colors = ButtonDefaults.buttonColors(containerColor = AccentBlue),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(42.dp),
                    ) {
                        Icon(Icons.Default.AutoFixHigh, null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("✨ 一键 1:1 替换跟随精灵", fontWeight = FontWeight.Bold, fontSize = 13.5.sp)
                    }
                }
            }
        }

        // Active modified follow pets quick section
        if (modifiedItems.isNotEmpty()) {
            item {
                Text(
                    "已替换的跟随精灵 (${modifiedItems.size})",
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.Bold,
                    color = AccentTeal,
                    modifier = Modifier.padding(horizontal = 4.dp),
                )
            }
            items(modifiedItems, key = { "mod_${it.pid}" }) { item ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, AccentTeal),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text("${item.name} (#${item.pid})", fontWeight = FontWeight.Bold, fontSize = 13.sp, color = TextPrimary)
                            Text("✨ ${item.modDesc}", fontSize = 11.5.sp, color = AccentTeal)
                        }
                        OutlinedButton(
                            onClick = { onRestoreFollow(item) },
                            enabled = !busy,
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 2.dp),
                            modifier = Modifier.height(30.dp),
                        ) {
                            Text("还原", fontSize = 11.5.sp, color = AccentRose)
                        }
                    }
                }
            }
        }

        // Quick Search Picker from 5,841 FollowPackage entries
        item {
            OutlinedTextField(
                value = searchQuery,
                onValueChange = { searchQuery = it },
                placeholder = { Text("快搜跟随精灵名称或 ID，点按钮自动填入上方输入框...", fontSize = 12.5.sp) },
                leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
                trailingIcon = {
                    if (searchQuery.isNotEmpty()) {
                        IconButton(onClick = { searchQuery = "" }) {
                            Icon(Icons.Default.Close, null, modifier = Modifier.size(16.dp))
                        }
                    }
                },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
        }

        if (searching && searchResults.isEmpty()) {
            item {
                Box(Modifier.fillMaxWidth().padding(20.dp), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(modifier = Modifier.size(24.dp))
                }
            }
        } else {
            items(searchResults, key = { it.pid }) { item ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = BgCard),
                    border = BorderStroke(1.dp, if (item.modified) AccentTeal else BorderBlue),
                    shape = RoundedCornerShape(10.dp),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 10.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Column(Modifier.weight(1f)) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Text(
                                    item.name,
                                    fontWeight = FontWeight.SemiBold,
                                    fontSize = 13.sp,
                                    color = TextPrimary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    modifier = Modifier.weight(1f, fill = false),
                                )
                                Text("#${item.pid}", fontSize = 11.sp, color = TextSec)
                            }
                            Text(
                                "${item.bundleName} · ${item.fsize / 1024} KB · ${if (item.cached) "已缓存" else "云端拉取"}",
                                fontSize = 10.5.sp,
                                color = if (item.cached) AccentEmerald else TextSec,
                            )
                        }
                        FilledTonalButton(
                            onClick = { targetPid = item.pid },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                            modifier = Modifier.height(28.dp),
                        ) {
                            Text("设目标", fontSize = 11.sp)
                        }
                        OutlinedButton(
                            onClick = { sourcePid = item.pid },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                            modifier = Modifier.height(28.dp),
                        ) {
                            Text("设来源", fontSize = 11.sp)
                        }
                    }
                }
            }
        }
    }
}

// =========================================================================
// Sub-Tab 3: NoNo Appearance (93 Items: MainPanel / Scene / NoNoPet / Chips)
// =========================================================================
@Composable
private fun NonoAppearanceSubTab(
    engine: AvatarDressupEngine,
    targets: List<AvatarDressupEngine.NonoTargetItem>,
    refreshKey: Int,
    busy: Boolean,
    onPickTexture: (AvatarDressupEngine.NonoTargetItem) -> Unit,
    onSwapNono: (AvatarDressupEngine.NonoTargetItem, AvatarDressupEngine.NonoTargetItem) -> Unit,
    onRestoreNono: (AvatarDressupEngine.NonoTargetItem) -> Unit,
) {
    var catFilter by remember { mutableStateOf("all") } // all | mainpanel | scene | nonopet | chip
    var query by remember { mutableStateOf("") }
    var selectedTarget by remember { mutableStateOf<AvatarDressupEngine.NonoTargetItem?>(null) }

    val filtered = remember(targets, catFilter, query) {
        val q = query.trim().lowercase()
        targets.filter { t ->
            (catFilter == "all" || t.category == catFilter) &&
                (q.isEmpty() || q in t.name.lowercase() || q in t.targetKey.lowercase() || q in t.bundleName.lowercase())
        }
    }
    val countsByCat = remember(targets) { targets.groupingBy { it.category }.eachCount() }
    val rows = remember(filtered) { filtered.chunked(2) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, if (selectedTarget != null) AccentAmber else BorderBlue),
                shape = RoundedCornerShape(14.dp),
            ) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    val tgt = selectedTarget
                    if (tgt == null) {
                        Text(
                            "🤖 NoNo 外观定制：涵盖大厅大 NoNo（自动与主页动态壁纸共存）、地图跟随 NoNo、NoNo 形态 Spine 与芯片图标，支持「🎨 换贴图」或「🎯 选中目标 → ✨ 换成它」1:1 互换！",
                            fontSize = 12.sp,
                            color = TextSec,
                        )
                    } else {
                        Surface(
                            color = AccentAmber.copy(alpha = 0.14f),
                            shape = RoundedCornerShape(10.dp),
                            border = BorderStroke(1.dp, AccentAmber.copy(alpha = 0.6f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Text(
                                        "🎯 已选中目标 NoNo：${tgt.name}",
                                        fontSize = 12.5.sp,
                                        fontWeight = FontWeight.Bold,
                                        color = AccentAmber,
                                    )
                                    Text(
                                        "点下方任意其他 NoNo 卡片的「✨ 换成它」即可互换外观贴图！",
                                        fontSize = 11.5.sp,
                                        color = TextPrimary,
                                    )
                                }
                                TextButton(onClick = { selectedTarget = null }) {
                                    Text("取消", fontSize = 12.sp, color = AccentRose)
                                }
                            }
                        }
                    }

                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val cats = listOf(
                            "all" to "全部 (${targets.size})",
                            "mainpanel" to "主界面 (${countsByCat["mainpanel"] ?: 0})",
                            "scene" to "场景跟随 (${countsByCat["scene"] ?: 0})",
                            "nonopet" to "形态 Spine (${countsByCat["nonopet"] ?: 0})",
                            "chip" to "芯片 (${countsByCat["chip"] ?: 0})",
                        )
                        items(cats) { (code, label) ->
                            FilterChip(
                                selected = catFilter == code,
                                onClick = { catFilter = code },
                                label = { Text(label, fontSize = 11.5.sp) },
                            )
                        }
                    }

                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        placeholder = { Text("搜 NoNo 名称、形态或芯片编号...", fontSize = 12.5.sp) },
                        leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
                        trailingIcon = {
                            if (query.isNotEmpty()) {
                                IconButton(onClick = { query = "" }) {
                                    Icon(Icons.Default.Close, null, modifier = Modifier.size(16.dp))
                                }
                            }
                        },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        }

        items(rows, key = { pair -> pair.joinToString("_") { it.targetKey } }) { pair ->
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                for (item in pair) {
                    val isTarget = selectedTarget?.targetKey == item.targetKey
                    NonoGridCard(
                        engine = engine,
                        item = item,
                        isSelectedTarget = isTarget,
                        hasTargetSelected = selectedTarget != null,
                        refreshKey = refreshKey,
                        busy = busy,
                        modifier = Modifier.weight(1f),
                        onPickTexture = { onPickTexture(item) },
                        onSelectTarget = { selectedTarget = if (isTarget) null else item },
                        onApplyAsSource = {
                            val tgt = selectedTarget
                            if (tgt != null && tgt.targetKey != item.targetKey) {
                                onSwapNono(tgt, item)
                                selectedTarget = null
                            }
                        },
                        onRestore = { onRestoreNono(item) },
                    )
                }
                if (pair.size == 1) {
                    Spacer(Modifier.weight(1f))
                }
            }
        }
    }
}

@Composable
private fun NonoGridCard(
    engine: AvatarDressupEngine,
    item: AvatarDressupEngine.NonoTargetItem,
    isSelectedTarget: Boolean,
    hasTargetSelected: Boolean,
    refreshKey: Int,
    busy: Boolean,
    modifier: Modifier,
    onPickTexture: () -> Unit,
    onSelectTarget: () -> Unit,
    onApplyAsSource: () -> Unit,
    onRestore: () -> Unit,
) {
    val borderColor = when {
        isSelectedTarget -> AccentAmber
        item.modified -> AccentTeal
        else -> BorderBlue
    }
    Card(
        colors = CardDefaults.cardColors(containerColor = BgCard),
        border = BorderStroke(if (isSelectedTarget) 1.8.dp else 1.dp, borderColor),
        shape = RoundedCornerShape(12.dp),
        modifier = modifier,
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                DressupPreviewThumb(
                    engine = engine,
                    kind = "nono_tex",
                    itemId = item.targetKey,
                    refreshKey = refreshKey,
                    modifier = Modifier.size(50.dp),
                )
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(
                        item.name,
                        fontWeight = FontWeight.Bold,
                        fontSize = 12.5.sp,
                        color = TextPrimary,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        item.categoryLabel,
                        fontSize = 10.5.sp,
                        color = AccentBlue,
                    )
                }
            }

            if (item.modified) {
                Text(
                    "✨ ${item.modDesc}",
                    fontSize = 10.5.sp,
                    color = AccentTeal,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            } else {
                Text(
                    if (item.cached) "本地已缓存" else "未缓存（换图时自动拉取）",
                    fontSize = 10.5.sp,
                    color = if (item.cached) AccentEmerald else TextSec,
                )
            }

            if (hasTargetSelected && !isSelectedTarget) {
                Button(
                    onClick = onApplyAsSource,
                    enabled = !busy,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = AccentTeal),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(30.dp),
                ) {
                    Text("✨ 换成它", fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                }
            } else {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    FilledTonalButton(
                        onClick = onPickTexture,
                        enabled = !busy,
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                        modifier = Modifier
                            .weight(1f)
                            .height(30.dp),
                    ) {
                        Text("🎨 换贴图", fontSize = 11.sp)
                    }
                    OutlinedButton(
                        onClick = onSelectTarget,
                        enabled = !busy,
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                        modifier = Modifier.height(30.dp),
                    ) {
                        Text(if (isSelectedTarget) "✓ 目标" else "🎯 互换", fontSize = 11.sp)
                    }
                }
            }

            if (item.modified) {
                TextButton(
                    onClick = onRestore,
                    enabled = !busy,
                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp),
                    modifier = Modifier
                        .align(Alignment.End)
                        .height(26.dp),
                ) {
                    Text("还原此项", fontSize = 11.sp, color = AccentRose)
                }
            }
        }
    }
}
