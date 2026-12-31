package com.minakami.seerskin.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.view.ViewGroup
import android.widget.MediaController
import android.widget.VideoView
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.FileProvider
import com.minakami.seerskin.core.AndroidSkinEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.abs

/**
 * Standalone view model item for the "🎞️ 技能视频 & 无损倍速" panel.
 */
data class PetVideoItem(
    val pid: String,
    val name: String,
    val bundleName: String,
    val kind: String, // skilltimeline | game_video
    val cached: Boolean,
    val shareCached: Boolean = false,
    val hasTimeline: Boolean = false,
    val isModified: Boolean = false,
    val speed: Double = 1.0,
    val width: Int = 0,
    val height: Int = 0,
    val fps: Double = 0.0,
    val durationSec: Double = 0.0,
    val sizeBytes: Long = 0L,
    val reencoded: Boolean = false,
) {
    companion object {
        fun fromEngine(
            src: AndroidSkinEngine.PetVideoItem,
            catalogNames: Map<String, String> = emptyMap(),
        ): PetVideoItem {
            val resolvedName = when {
                src.name.isNotBlank() && !src.name.startsWith("精灵 #") -> src.name
                !catalogNames[src.pid].isNullOrBlank() -> catalogNames[src.pid]!!
                !PetVideoSpeedHelper.KNOWN_VIDEO_NAMES[src.pid].isNullOrBlank() ->
                    PetVideoSpeedHelper.KNOWN_VIDEO_NAMES[src.pid]!!
                else -> src.name.ifBlank { "精灵 #${src.pid}" }
            }
            return PetVideoItem(
                pid = src.pid,
                name = resolvedName,
                bundleName = src.bundleName,
                kind = src.kind,
                cached = src.cached,
                shareCached = src.shareCached,
                hasTimeline = src.hasTimeline,
                isModified = src.isModified,
                speed = src.speed,
                width = src.width,
                height = src.height,
                fps = src.fps,
                durationSec = src.durationSec,
                sizeBytes = src.sizeBytes,
                reencoded = src.reencoded,
            )
        }
    }
}

/**
 * Self-contained scanning, lossless speed patching, restore & preview helper for pet skill videos.
 * Scans all `pskilltimeline_videos_*` and `pgame_videos_*` bundles in PetAnimPackage via AndroidSkinEngine.
 */
object PetVideoSpeedHelper {

    val SPEED_PRESETS: List<Double> = listOf(0.5, 1.5, 2.0, 3.0, 4.0, 5.0, 8.0)

    val KNOWN_VIDEO_NAMES: Map<String, String> = mapOf(
        "4000" to "混沌魔君索伦森",
        "4982" to "神流",
        "1400837" to "圣灵谱尼·专属演出",
        "1400871" to "帝皇之戎",
        "1400901" to "梦海引渡人·神流",
        "2900871" to "直至烈阳升起·帝皇之戎（变形后）",
    )

    fun formatSpeed(speed: Double): String =
        if (abs(speed - speed.toInt().toDouble()) < 1e-3) "${speed.toInt()}x" else "${speed}x"

    fun formatSize(bytes: Long): String = when {
        bytes <= 0L -> "未知体积"
        bytes >= 1024L * 1024L -> "%.1f MB".format(bytes / (1024.0 * 1024.0))
        else -> "%.0f KB".format(bytes / 1024.0)
    }

    fun scanVideos(
        engine: AndroidSkinEngine,
        catalogNames: Map<String, String> = emptyMap(),
    ): List<PetVideoItem> =
        engine.listAllPetVideos().map { PetVideoItem.fromEngine(it, catalogNames) }

    fun applySpeed(
        engine: AndroidSkinEngine,
        pid: String,
        speed: Double,
        syncTimeline: Boolean = true,
        reencodeSmooth: Boolean = false,
        log: (String) -> Unit = {},
    ): String = engine.setPetVideoSpeed(
        pid = pid,
        speed = speed,
        syncTimeline = syncTimeline,
        reencodeSmooth = reencodeSmooth,
        log = log,
    )

    fun restoreVideo(
        engine: AndroidSkinEngine,
        pid: String,
        log: (String) -> Unit = {},
    ): String = engine.restorePetVideo(pid, log)

    fun applySpeedAll(
        engine: AndroidSkinEngine,
        speed: Double,
        syncTimeline: Boolean = true,
        reencodeSmooth: Boolean = false,
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String = engine.setAllPetVideosSpeed(
        speed = speed,
        syncTimeline = syncTimeline,
        reencodeSmooth = reencodeSmooth,
        onProgress = onProgress,
        log = log,
    )

    fun restoreAllVideos(
        engine: AndroidSkinEngine,
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String = engine.setAllPetVideosSpeed(
        speed = 1.0,
        syncTimeline = true,
        reencodeSmooth = false,
        onProgress = onProgress,
        log = log,
    )

    /**
     * Extract or auto-fetch the pet's official/current MP4 into app cache for instant playback preview.
     */
    fun preparePreviewMp4(
        engine: AndroidSkinEngine,
        pid: String,
        log: (String) -> Unit = {},
    ): File {
        var info = engine.loadPetVideoForPreview(pid)
        if (info == null || !info.cached || info.mp4File == null || !info.mp4File.isFile) {
            engine.cachePetVideoFromCdn(pid, log)
            info = engine.loadPetVideoForPreview(pid)
        }
        val file = info?.mp4File
        require(file != null && file.isFile) { "未能提取精灵 #$pid 的技能演出 MP4 文件" }
        return file
    }

    /**
     * Launch an external system video player via FileProvider (copies into cache/shared_stickers first).
     */
    fun openExternalVideoPlayer(context: Context, mp4File: File): Boolean = try {
        val shareDir = File(context.cacheDir, "shared_stickers").apply { mkdirs() }
        val shareCopy = File(shareDir, "preview_${mp4File.name}")
        if (!shareCopy.isFile || shareCopy.length() != mp4File.length()) {
            mp4File.copyTo(shareCopy, overwrite = true)
        }
        val uri: Uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            shareCopy,
        )
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "video/mp4")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(Intent.createChooser(intent, "选择播放器打开技能视频"))
        true
    } catch (_: Throwable) {
        false
    }
}

/**
 * Standalone reusable "🎞️ 技能视频 & 无损倍速" Compose panel.
 * Supports scanning all `pskilltimeline_videos_*` & `pgame_videos_*` clips, speed selector
 * (0.5x / 1.5x / 2x / 3x / 4x / 5x / 8x), per-video & batch speed-up/restore, and in-app/external MP4 preview.
 */
@Composable
fun PetVideoSpeedSection(
    vm: StudioViewModel,
    modifier: Modifier = Modifier,
    scrollable: Boolean = true,
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()

    val catalogNameMap = remember(vm.catalog) {
        vm.catalog.associate { it.id to it.name }
    }

    var videos by remember { mutableStateOf<List<PetVideoItem>>(emptyList()) }
    var selectedSpeed by remember { mutableDoubleStateOf(2.0) }
    var syncTimeline by remember { mutableStateOf(true) }
    var reencodeSmooth by remember { mutableStateOf(false) }
    var localBusy by remember { mutableStateOf(false) }
    var busyHint by remember { mutableStateOf("") }
    var statusNotice by remember { mutableStateOf<String?>(null) }
    var statusIsError by remember { mutableStateOf(false) }
    var previewTarget by remember { mutableStateOf<Pair<PetVideoItem, File>?>(null) }

    fun refreshList() {
        if (!vm.gameValid) {
            videos = emptyList()
            return
        }
        scope.launch {
            val scanned = withContext(Dispatchers.IO) {
                runCatching { PetVideoSpeedHelper.scanVideos(vm.engine, catalogNameMap) }
                    .getOrElse { vm.petVideos.map { PetVideoItem.fromEngine(it, catalogNameMap) } }
            }
            videos = scanned
        }
    }

    LaunchedEffect(vm.gameValid, vm.petVideos, catalogNameMap.size) {
        if (!vm.gameValid) {
            videos = emptyList()
        } else if (vm.petVideos.isNotEmpty()) {
            videos = vm.petVideos.map { PetVideoItem.fromEngine(it, catalogNameMap) }
        } else {
            val scanned = withContext(Dispatchers.IO) {
                runCatching { PetVideoSpeedHelper.scanVideos(vm.engine, catalogNameMap) }.getOrDefault(emptyList())
            }
            videos = scanned
        }
    }

    fun runVideoOp(hint: String, block: suspend () -> String) {
        if (localBusy || vm.isBusy) return
        localBusy = true
        busyHint = hint
        statusNotice = null
        statusIsError = false
        scope.launch {
            try {
                val msg = withContext(Dispatchers.IO) { block() }
                statusNotice = msg
                statusIsError = false
                val scanned = withContext(Dispatchers.IO) {
                    runCatching { PetVideoSpeedHelper.scanVideos(vm.engine, catalogNameMap) }.getOrDefault(videos)
                }
                videos = scanned
            } catch (e: Throwable) {
                statusNotice = e.message ?: e.javaClass.simpleName
                statusIsError = true
            } finally {
                localBusy = false
                busyHint = ""
            }
        }
    }

    val isWorking = localBusy || vm.isBusy
    val modifiedCount = remember(videos) { videos.count { it.isModified } }
    val spdLabel = PetVideoSpeedHelper.formatSpeed(selectedSpeed)

    val containerModifier = if (scrollable) {
        modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(14.dp)
    } else {
        modifier
            .fillMaxWidth()
            .padding(vertical = 4.dp)
    }

    Column(
        modifier = containerModifier,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Header & Batch Control Card
        Card(
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
            shape = RoundedCornerShape(14.dp),
        ) {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = "🎞️ 技能视频 & 无损倍速",
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.5.sp,
                            color = TextPrimary,
                        )
                        Text(
                            text = "已扫描 ${videos.size} 支视频（含大招与专属过场）· 已调速 $modifiedCount 支",
                            fontSize = 11.5.sp,
                            color = TextSec,
                        )
                    }
                    IconButton(
                        onClick = { refreshList() },
                        enabled = vm.gameValid && !isWorking,
                    ) {
                        Icon(Icons.Default.Refresh, contentDescription = "刷新列表", tint = AccentBlue)
                    }
                }

                // Speed selector chips: 0.5x / 1.5x / 2x / 3x / 4x / 5x / 8x
                Text(
                    text = "选择目标倍速（当前：$spdLabel）",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = TextPrimary,
                )
                LazyRow(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    items(PetVideoSpeedHelper.SPEED_PRESETS, key = { it }) { preset ->
                        val active = abs(selectedSpeed - preset) < 1e-3
                        FilterChip(
                            selected = active,
                            onClick = { selectedSpeed = preset },
                            label = {
                                Text(
                                    PetVideoSpeedHelper.formatSpeed(preset),
                                    fontSize = 12.sp,
                                    fontWeight = if (active) FontWeight.Bold else FontWeight.Normal,
                                )
                            },
                        )
                    }
                }

                // Options: Timeline Sync & Lossless / Smooth Re-encode
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .background(Color(0x1E14B8A6))
                        .clickable { syncTimeline = !syncTimeline }
                        .padding(horizontal = 8.dp, vertical = 2.dp),
                ) {
                    Checkbox(checked = syncTimeline, onCheckedChange = { syncTimeline = it })
                    Text(
                        "同步加速 SkillTimeline 时间轴（推荐，彻底避免播完僵直）",
                        fontSize = 11.5.sp,
                        color = AccentTeal,
                    )
                }

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .background(Color(0x1E38BDF8))
                        .clickable { reencodeSmooth = !reencodeSmooth }
                        .padding(horizontal = 8.dp, vertical = 2.dp),
                ) {
                    Checkbox(checked = reencodeSmooth, onCheckedChange = { reencodeSmooth = it })
                    Text(
                        if (reencodeSmooth) "当前模式：720p·30fps 流畅重编码（防高倍速超帧卡顿）"
                        else "当前模式：零重编码无损改头（秒写完成，勾选可切 720p 重编码）",
                        fontSize = 11.5.sp,
                        color = TextSkyHighlight,
                    )
                }

                // Batch actions
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        onClick = {
                            runVideoOp("正在一键加速全部视频至 $spdLabel...") {
                                PetVideoSpeedHelper.applySpeedAll(
                                    engine = vm.engine,
                                    speed = selectedSpeed,
                                    syncTimeline = syncTimeline,
                                    reencodeSmooth = reencodeSmooth,
                                    onProgress = { p ->
                                        scope.launch(Dispatchers.Main.immediate) { busyHint = p }
                                    },
                                )
                            }
                        },
                        enabled = vm.gameValid && videos.isNotEmpty() && !isWorking,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp),
                        modifier = Modifier.weight(1.2f),
                    ) {
                        Text("⚡ 一键加速全部 ($spdLabel)", fontSize = 12.sp, maxLines = 1)
                    }
                    OutlinedButton(
                        onClick = {
                            runVideoOp("正在恢复全部技能视频为原速...") {
                                PetVideoSpeedHelper.restoreAllVideos(
                                    engine = vm.engine,
                                    onProgress = { p ->
                                        scope.launch(Dispatchers.Main.immediate) { busyHint = p }
                                    },
                                )
                            }
                        },
                        enabled = vm.gameValid && modifiedCount > 0 && !isWorking,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("↩️ 全部恢复原速", fontSize = 12.sp, maxLines = 1)
                    }
                }

                if (localBusy && busyHint.isNotEmpty()) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(BgElev)
                            .padding(horizontal = 10.dp, vertical = 8.dp),
                    ) {
                        CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                        Text(busyHint, fontSize = 11.5.sp, color = TextPrimary, maxLines = 2)
                    }
                }

                if (!statusNotice.isNullOrBlank()) {
                    Surface(
                        color = if (statusIsError) Color(0x28EF4444) else Color(0x2210B981),
                        shape = RoundedCornerShape(8.dp),
                        border = BorderStroke(
                            1.dp,
                            if (statusIsError) AccentDanger.copy(alpha = 0.5f) else AccentEmerald.copy(alpha = 0.5f),
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = statusNotice!!,
                            fontSize = 11.5.sp,
                            color = if (statusIsError) AccentRose else AccentEmerald,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                        )
                    }
                }
            }
        }

        // Video list
        if (!vm.gameValid) {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(12.dp),
            ) {
                Text(
                    text = "请先完成游戏目录授权，即可自动扫描 PetAnimPackage 中的全部技能演出与过场视频。",
                    fontSize = 12.5.sp,
                    color = TextSec,
                    modifier = Modifier.padding(14.dp),
                )
            }
        } else if (videos.isEmpty()) {
            Card(
                colors = CardDefaults.cardColors(containerColor = BgCard),
                border = BorderStroke(1.dp, BorderBlue),
                shape = RoundedCornerShape(12.dp),
            ) {
                Text(
                    text = "当前清单中暂未发现 pskilltimeline_videos_* 或 pgame_videos_* 视频包。",
                    fontSize = 12.5.sp,
                    color = TextSec,
                    modifier = Modifier.padding(14.dp),
                )
            }
        } else {
            videos.forEach { item ->
                key(item.pid, item.bundleName) {
                    PetVideoSpeedItemCard(
                        item = item,
                        targetSpeed = selectedSpeed,
                        enabled = vm.gameValid && !isWorking,
                        onApplySpeed = {
                            runVideoOp("正在将 #${item.pid} ${item.name} 写入 $spdLabel...") {
                                PetVideoSpeedHelper.applySpeed(
                                    engine = vm.engine,
                                    pid = item.pid,
                                    speed = selectedSpeed,
                                    syncTimeline = syncTimeline,
                                    reencodeSmooth = reencodeSmooth,
                                )
                            }
                        },
                        onRestore = {
                            runVideoOp("正在恢复 #${item.pid} ${item.name} 原速...") {
                                PetVideoSpeedHelper.restoreVideo(vm.engine, item.pid)
                            }
                        },
                        onPreview = {
                            if (isWorking) return@PetVideoSpeedItemCard
                            localBusy = true
                            busyHint = "正在提取 #${item.pid} ${item.name} 预览视频..."
                            statusNotice = null
                            statusIsError = false
                            scope.launch {
                                try {
                                    val mp4 = withContext(Dispatchers.IO) {
                                        PetVideoSpeedHelper.preparePreviewMp4(vm.engine, item.pid)
                                    }
                                    previewTarget = item to mp4
                                } catch (e: Throwable) {
                                    statusNotice = "预览提取失败：${e.message ?: e.javaClass.simpleName}"
                                    statusIsError = true
                                } finally {
                                    localBusy = false
                                    busyHint = ""
                                }
                            }
                        },
                    )
                }
            }
        }
    }

    // Built-in VideoView preview dialog with external player fallback
    val activePreview = previewTarget
    if (activePreview != null) {
        PetVideoQuickPreviewDialog(
            item = activePreview.first,
            mp4File = activePreview.second,
            onOpenExternal = {
                val ok = PetVideoSpeedHelper.openExternalVideoPlayer(ctx, activePreview.second)
                if (!ok) {
                    statusNotice = "未找到可用的外部视频播放器"
                    statusIsError = true
                }
            },
            onDismiss = { previewTarget = null },
        )
    }
}

@Composable
private fun PetVideoSpeedItemCard(
    item: PetVideoItem,
    targetSpeed: Double,
    enabled: Boolean,
    onApplySpeed: () -> Unit,
    onRestore: () -> Unit,
    onPreview: () -> Unit,
) {
    val speedBadgeText = when {
        item.isModified && abs(item.speed - 1.0) >= 1e-3 -> PetVideoSpeedHelper.formatSpeed(item.speed)
        item.isModified -> "已替换"
        else -> "原速 1x"
    }
    val speedBadgeColor = if (item.isModified) AccentTeal else TextSec
    val speedBadgeBg = if (item.isModified) Color(0x2214B8A6) else BgElev
    val targetLabel = PetVideoSpeedHelper.formatSpeed(targetSpeed)

    Card(
        colors = CardDefaults.cardColors(containerColor = BgCard),
        border = BorderStroke(
            1.dp,
            if (item.isModified) AccentTeal.copy(alpha = 0.65f) else BorderBlue,
        ),
        shape = RoundedCornerShape(12.dp),
    ) {
        Column(
            modifier = Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.Top,
            ) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(
                        text = "${item.name} #${item.pid}",
                        fontWeight = FontWeight.Bold,
                        fontSize = 14.sp,
                        color = TextPrimary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        text = item.bundleName,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 10.5.sp,
                        color = TextSec,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    val metaLine = buildString {
                        append(if (item.kind == "skilltimeline") "技能大招视频" else "专属过场视频")
                        append(" · ")
                        append(PetVideoSpeedHelper.formatSize(item.sizeBytes))
                        if (item.durationSec > 0.0) append(" · %.1fs".format(item.durationSec))
                        if (item.width > 0 && item.height > 0) append(" · ${item.width}×${item.height}")
                    }
                    Text(
                        text = metaLine,
                        fontSize = 11.5.sp,
                        color = TextSec,
                    )
                }

                Column(
                    horizontalAlignment = Alignment.End,
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    VideoSpeedTagPill(speedBadgeText, speedBadgeColor, speedBadgeBg)
                    val cacheTag = when {
                        item.cached -> Triple("已缓存", AccentEmerald, Color(0x2210B981))
                        item.shareCached -> Triple("共享缓存", AccentTeal, Color(0x2214B8A6))
                        else -> Triple("云端按需", AccentAmber, Color(0x22F59E0B))
                    }
                    VideoSpeedTagPill(cacheTag.first, cacheTag.second, cacheTag.third)
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Button(
                    onClick = onApplySpeed,
                    enabled = enabled,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1.25f),
                ) {
                    Text("⏩ 写入 $targetLabel", fontSize = 11.5.sp, maxLines = 1)
                }
                OutlinedButton(
                    onClick = onRestore,
                    enabled = enabled && item.isModified,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f),
                ) {
                    Text("↩️ 恢复原速", fontSize = 11.5.sp, maxLines = 1)
                }
                FilledTonalButton(
                    onClick = onPreview,
                    enabled = enabled,
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    modifier = Modifier.weight(1f),
                ) {
                    Text("🎬 播放预览", fontSize = 11.5.sp, maxLines = 1)
                }
            }
        }
    }
}

@Composable
private fun VideoSpeedTagPill(text: String, textColor: Color, bgColor: Color) {
    Surface(
        color = bgColor,
        shape = RoundedCornerShape(999.dp),
    ) {
        Text(
            text = text,
            color = textColor,
            fontSize = 10.5.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
        )
    }
}

@Composable
private fun PetVideoQuickPreviewDialog(
    item: PetVideoItem,
    mp4File: File,
    onOpenExternal: () -> Unit,
    onDismiss: () -> Unit,
) {
    var playError by remember(mp4File.absolutePath) { mutableStateOf<String?>(null) }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .widthIn(max = 560.dp)
                .fillMaxWidth(0.94f)
                .wrapContentHeight(),
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
        ) {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = "🎬 ${item.name} #${item.pid}",
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.sp,
                            color = TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = buildString {
                                append(item.bundleName)
                                if (item.isModified && abs(item.speed - 1.0) >= 1e-3) {
                                    append(" · 当前 ${PetVideoSpeedHelper.formatSpeed(item.speed)}")
                                }
                            },
                            fontSize = 11.sp,
                            color = TextSec,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = TextSec)
                    }
                }

                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .aspectRatio(16f / 9f)
                        .clip(RoundedCornerShape(12.dp))
                        .background(Color.Black),
                    contentAlignment = Alignment.Center,
                ) {
                    AndroidView(
                        modifier = Modifier.fillMaxSize(),
                        factory = { ctx ->
                            VideoView(ctx).apply {
                                layoutParams = ViewGroup.LayoutParams(
                                    ViewGroup.LayoutParams.MATCH_PARENT,
                                    ViewGroup.LayoutParams.MATCH_PARENT,
                                )
                                val controller = MediaController(ctx)
                                controller.setAnchorView(this)
                                setMediaController(controller)
                                setOnPreparedListener { mp ->
                                    mp.isLooping = true
                                    start()
                                }
                                setOnErrorListener { _, what, extra ->
                                    playError = "内置播放器解码异常 ($what/$extra)，可点击下方用外部播放器打开"
                                    true
                                }
                                setVideoPath(mp4File.absolutePath)
                            }
                        },
                        onRelease = { vv ->
                            try { vv.stopPlayback() } catch (_: Throwable) {}
                        },
                    )
                }

                if (playError != null) {
                    Text(
                        text = playError!!,
                        fontSize = 11.5.sp,
                        color = AccentRose,
                    )
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    FilledTonalButton(
                        onClick = onOpenExternal,
                        modifier = Modifier.weight(1.2f),
                    ) {
                        Icon(Icons.Default.OpenInNew, null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("外部播放器打开", fontSize = 12.sp)
                    }
                    OutlinedButton(
                        onClick = onDismiss,
                        modifier = Modifier.weight(0.8f),
                    ) {
                        Text("关闭", fontSize = 12.sp)
                    }
                }
            }
        }
    }
}
