package com.minakami.seerskin.ui

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.SurfaceTexture
import android.media.MediaPlayer
import android.view.Surface
import android.view.TextureView
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTransformGestures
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
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.FileProvider
import com.minakami.seerskin.core.AndroidSkinEngine
import com.minakami.seerskin.core.PetAnimationEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.net.URLDecoder
import kotlin.math.roundToInt

/**
 * Interactive 60FPS FTRuntime / Spine 4.0 pet animation & skill-video showcase dialog.
 * Lets users inspect standby/attack/sa/cp/hit/transform animations AND skill cutscene videos before swapping.
 */
@Composable
fun PetAnimationPreviewDialog(
    initialPid: String,
    vm: StudioViewModel,
    onPickTarget: (String) -> Unit,
    onPickSkin: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    var activePid by remember(initialPid) { mutableStateOf(initialPid.trim()) }
    var reloadKey by remember { mutableIntStateOf(0) }
    var videoReloadKey by remember { mutableIntStateOf(0) }
    var isLoading by remember { mutableStateOf(true) }
    var isCachingUncached by remember { mutableStateOf(false) }
    var isCachingVideo by remember { mutableStateOf(false) }
    var loadError by remember { mutableStateOf<String?>(null) }
    var videoError by remember { mutableStateOf<String?>(null) }
    var loadedAnim by remember { mutableStateOf<PetAnimationEngine.LoadedPetAnimation?>(null) }
    var videoInfo by remember { mutableStateOf<AndroidSkinEngine.PetVideoPreviewInfo?>(null) }
    var showVideoMode by remember { mutableStateOf(false) }
    var darkBg by remember { mutableStateOf(true) }

    // Recycle decoded atlas bitmap whenever switched or dismissed
    DisposableEffect(loadedAnim) {
        val ft = loadedAnim as? PetAnimationEngine.LoadedPetAnimation.FTRuntime
        onDispose {
            if (ft != null && !ft.atlasBitmap.isRecycled) {
                ft.atlasBitmap.recycle()
            }
        }
    }

    LaunchedEffect(activePid, reloadKey) {
        isLoading = true
        loadError = null
        loadedAnim = null
        showVideoMode = false
        try {
            val res = withContext(Dispatchers.IO) { vm.loadPetAnimation(activePid) }
            loadedAnim = res
        } catch (e: Throwable) {
            loadError = e.message ?: e.javaClass.simpleName
        } finally {
            isLoading = false
        }
    }

    LaunchedEffect(activePid, videoReloadKey) {
        videoError = null
        videoInfo = try {
            vm.loadPetVideoForPreview(activePid)
        } catch (_: Throwable) {
            null
        }
    }

    val curItem = remember(activePid, vm.catalog) {
        vm.catalog.firstOrNull { it.id == activePid }
    }
    val headerName = loadedAnim?.name ?: curItem?.name ?: "精灵 #$activePid"
    val forms = loadedAnim?.forms.orEmpty()

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .widthIn(max = 560.dp)
                .fillMaxWidth(0.95f)
                .wrapContentHeight(),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = Color(0xFF0F172A)),
            border = BorderStroke(1.dp, Color(0xFF2B416E)),
        ) {
            Column(
                modifier = Modifier
                    .verticalScroll(rememberScrollState())
                    .padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                // Header
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = "🎬 $headerName #$activePid",
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.5.sp,
                            color = Color(0xFFF1F5F9),
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        val noteText = when {
                            showVideoMode && videoInfo != null -> {
                                val v = videoInfo!!
                                buildString {
                                    append(if (v.kind == "skilltimeline") "SkillTimeline 技能演出视频" else "专属过场视频")
                                    if (v.cached && v.width > 0) append(" · ${v.width}×${v.height} · ${v.durationSec}s")
                                    if (v.speed != 1.0) append(" · ${v.speed}x")
                                }
                            }
                            loadedAnim is PetAnimationEngine.LoadedPetAnimation.FTRuntime -> {
                                val a = loadedAnim as PetAnimationEngine.LoadedPetAnimation.FTRuntime
                                buildString {
                                    append("FTRuntime 60FPS 原生演出 · ${a.clip.sequences.size} 个动作")
                                    if (a.note.isNotEmpty()) append(" · ${a.note}")
                                }
                            }
                            loadedAnim is PetAnimationEngine.LoadedPetAnimation.Spine4 -> {
                                val a = loadedAnim as PetAnimationEngine.LoadedPetAnimation.Spine4
                                buildString {
                                    if (a.companions.isNotEmpty()) {
                                        append("Spine 4.0 双骨架合体演出")
                                        if (a.animations.isNotEmpty()) append(" · ${a.animations.size} 个动作")
                                    } else {
                                        append("Spine 4.0 骨骼演出")
                                        if (a.animations.isNotEmpty()) append(" · ${a.animations.size} 个动作")
                                    }
                                    if (a.note.isNotEmpty()) append(" · ${a.note}")
                                }
                            }
                            loadedAnim is PetAnimationEngine.LoadedPetAnimation.Uncached -> "本地尚未缓存该精灵模型"
                            loadedAnim is PetAnimationEngine.LoadedPetAnimation.Unsupported -> "暂不支持预览"
                            else -> if (isLoading) "正在解包并解析动作序列..." else "加载失败"
                        }
                        Text(
                            text = noteText,
                            fontSize = 11.5.sp,
                            color = Color(0xFF94A3B8),
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        IconButton(onClick = { darkBg = !darkBg }) {
                            Icon(
                                if (darkBg) Icons.Default.LightMode else Icons.Default.DarkMode,
                                contentDescription = "切换背景",
                                tint = Color(0xFF93C5FD),
                            )
                        }
                        IconButton(onClick = onDismiss) {
                            Icon(Icons.Default.Close, contentDescription = "关闭", tint = Color(0xFF94A3B8))
                        }
                    }
                }

                // Dual-form switcher + Action / Video mode switcher
                if (forms.size > 1 || videoInfo != null) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        forms.forEach { f ->
                            FilterChip(
                                selected = f.pid == activePid,
                                onClick = { activePid = f.pid },
                                label = { Text("${f.label} #${f.pid}", fontSize = 11.5.sp, maxLines = 1) },
                            )
                        }
                        if (videoInfo != null) {
                            val v = videoInfo!!
                            FilterChip(
                                selected = !showVideoMode,
                                onClick = { showVideoMode = false },
                                label = { Text("✨ 动作演出", fontSize = 11.5.sp, maxLines = 1) },
                            )
                            FilterChip(
                                selected = showVideoMode,
                                onClick = { showVideoMode = true },
                                label = {
                                    val mb = "%.1f MB".format(v.sizeBytes / (1024.0 * 1024.0))
                                    Text(
                                        if (v.cached) "🎬 技能视频" else "🎬 技能视频($mb)",
                                        fontSize = 11.5.sp,
                                        maxLines = 1,
                                    )
                                },
                            )
                        }
                    }
                }

                // Body
                if (showVideoMode && videoInfo != null) {
                    val v = videoInfo!!
                    if (v.cached && v.mp4File != null) {
                        PetVideoTexturePlayer(video = v)
                    } else {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(220.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color(0xFF0B1324))
                                .padding(18.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Column(
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                val mb = "%.1f MB".format(v.sizeBytes / (1024.0 * 1024.0))
                                Text(
                                    "精灵 #$activePid 技能演出视频尚未缓存（约 $mb）",
                                    fontWeight = FontWeight.SemiBold,
                                    fontSize = 13.5.sp,
                                    color = Color(0xFFE2E8F0),
                                )
                                Text(
                                    "安卓端大招视频为按需下载，点下方即可从官服拉取并立刻在软件里播放（同步可用于演出倍速）！",
                                    fontSize = 12.sp,
                                    color = Color(0xFF94A3B8),
                                )
                                if (videoError != null) {
                                    Text("拉取失败：$videoError", color = Color(0xFFFCA5A5), fontSize = 11.5.sp)
                                }
                                Button(
                                    onClick = { if (!isCachingVideo) isCachingVideo = true },
                                    enabled = !isCachingVideo && vm.gameValid,
                                ) {
                                    if (isCachingVideo) {
                                        CircularProgressIndicator(
                                            modifier = Modifier.size(16.dp),
                                            strokeWidth = 2.dp,
                                            color = Color.White,
                                        )
                                        Spacer(Modifier.width(8.dp))
                                        Text("正在拉取视频 ($mb)...", fontSize = 12.5.sp)
                                    } else {
                                        Icon(Icons.Default.Download, null, modifier = Modifier.size(16.dp))
                                        Spacer(Modifier.width(6.dp))
                                        Text("📥 拉取并播放技能视频", fontSize = 12.5.sp)
                                    }
                                }
                            }
                        }
                        if (isCachingVideo) {
                            LaunchedEffect(activePid) {
                                try {
                                    vm.cachePetVideoForPreview(activePid)
                                    videoReloadKey++
                                } catch (e: Throwable) {
                                    videoError = e.message ?: "拉取失败"
                                } finally {
                                    isCachingVideo = false
                                }
                            }
                        }
                    }
                } else {
                    when {
                        isLoading -> {
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(280.dp)
                                    .clip(RoundedCornerShape(12.dp))
                                    .background(Color(0xFF0A0F1E)),
                                contentAlignment = Alignment.Center,
                            ) {
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    CircularProgressIndicator(color = Color(0xFF38BDF8))
                                    Text("正在解包并解码图集...", fontSize = 12.5.sp, color = Color(0xFF94A3B8))
                                }
                            }
                        }

                        loadError != null -> {
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(220.dp)
                                    .clip(RoundedCornerShape(12.dp))
                                    .background(Color(0xFF1F1621))
                                    .padding(16.dp),
                                contentAlignment = Alignment.Center,
                            ) {
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    Text("加载失败：$loadError", color = Color(0xFFFCA5A5), fontSize = 12.5.sp)
                                    OutlinedButton(onClick = { reloadKey++ }) {
                                        Text("重试", fontSize = 12.sp)
                                    }
                                }
                            }
                        }

                        loadedAnim is PetAnimationEngine.LoadedPetAnimation.Uncached -> {
                            val u = loadedAnim as PetAnimationEngine.LoadedPetAnimation.Uncached
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(220.dp)
                                    .clip(RoundedCornerShape(12.dp))
                                    .background(Color(0xFF0B1324))
                                    .padding(18.dp),
                                contentAlignment = Alignment.Center,
                            ) {
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    Text(
                                        "精灵 #${u.resolvedPid} 模型包尚未缓存到本地",
                                        fontWeight = FontWeight.SemiBold,
                                        fontSize = 13.5.sp,
                                        color = Color(0xFFE2E8F0),
                                    )
                                    Text(
                                        "可一键从官服 CDN 拉取模型包，下载完立刻就能在软件里看全部演出动画！",
                                        fontSize = 12.sp,
                                        color = Color(0xFF94A3B8),
                                    )
                                    Button(
                                        onClick = { if (!isCachingUncached) isCachingUncached = true },
                                        enabled = !isCachingUncached && vm.gameValid,
                                    ) {
                                        if (isCachingUncached) {
                                            CircularProgressIndicator(
                                                modifier = Modifier.size(16.dp),
                                                strokeWidth = 2.dp,
                                                color = Color.White,
                                            )
                                            Spacer(Modifier.width(8.dp))
                                            Text("正在从官服拉取...", fontSize = 12.5.sp)
                                        } else {
                                            Icon(Icons.Default.Download, null, modifier = Modifier.size(16.dp))
                                            Spacer(Modifier.width(6.dp))
                                            Text("📥 拉取缓存并播放演出", fontSize = 12.5.sp)
                                        }
                                    }
                                }
                            }
                            if (isCachingUncached) {
                                LaunchedEffect(u.resolvedPid) {
                                    try {
                                        vm.cachePetForPreview(u.resolvedPid)
                                        reloadKey++
                                    } catch (e: Throwable) {
                                        loadError = e.message ?: "拉取失败"
                                    } finally {
                                        isCachingUncached = false
                                    }
                                }
                            }
                        }

                        loadedAnim is PetAnimationEngine.LoadedPetAnimation.Unsupported -> {
                            val un = loadedAnim as PetAnimationEngine.LoadedPetAnimation.Unsupported
                            Box(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(200.dp)
                                    .clip(RoundedCornerShape(12.dp))
                                    .background(Color(0xFF0B1324))
                                    .padding(16.dp),
                                contentAlignment = Alignment.Center,
                            ) {
                                Text(un.message, fontSize = 12.5.sp, color = Color(0xFF94A3B8))
                            }
                        }

                        loadedAnim is PetAnimationEngine.LoadedPetAnimation.FTRuntime -> {
                            FTRuntimePlayerView(
                                anim = loadedAnim as PetAnimationEngine.LoadedPetAnimation.FTRuntime,
                                darkBg = darkBg,
                            )
                        }

                        loadedAnim is PetAnimationEngine.LoadedPetAnimation.Spine4 -> {
                            val spAnim = loadedAnim as PetAnimationEngine.LoadedPetAnimation.Spine4
                            key(spAnim.pid, spAnim.companions.size, spAnim.animations.size) {
                                Spine4WebPlayerView(
                                    anim = spAnim,
                                    darkBg = darkBg,
                                )
                            }
                        }
                    }
                }

                // Footer action buttons
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(
                        onClick = {
                            onPickTarget(activePid)
                            onDismiss()
                        },
                        modifier = Modifier.weight(1f),
                    ) { Text("设为目标 #$activePid", fontSize = 12.sp, maxLines = 1) }
                    FilledTonalButton(
                        onClick = {
                            onPickSkin(activePid)
                            onDismiss()
                        },
                        modifier = Modifier.weight(1f),
                    ) { Text("设为皮肤 #$activePid", fontSize = 12.sp, maxLines = 1) }
                }
            }
        }
    }
}

/**
 * 60FPS interactive preview dialog for a compiled local SWF custom `.bundle` before installing into the game.
 */
@Composable
fun LocalBundleAnimationPreviewDialog(
    bundleFile: java.io.File,
    title: String,
    vm: StudioViewModel,
    onInstallClick: () -> Unit,
    onDismiss: () -> Unit,
) {
    var isLoading by remember(bundleFile.absolutePath) { mutableStateOf(true) }
    var loadError by remember(bundleFile.absolutePath) { mutableStateOf<String?>(null) }
    var loadedAnim by remember(bundleFile.absolutePath) { mutableStateOf<PetAnimationEngine.LoadedPetAnimation?>(null) }
    var darkBg by remember { mutableStateOf(true) }

    DisposableEffect(loadedAnim) {
        val ft = loadedAnim as? PetAnimationEngine.LoadedPetAnimation.FTRuntime
        onDispose {
            if (ft != null && !ft.atlasBitmap.isRecycled) {
                ft.atlasBitmap.recycle()
            }
        }
    }

    LaunchedEffect(bundleFile.absolutePath) {
        isLoading = true
        loadError = null
        loadedAnim = null
        try {
            loadedAnim = withContext(Dispatchers.IO) { vm.loadLocalBundleAnimation(bundleFile, title) }
        } catch (e: Throwable) {
            loadError = e.message ?: e.javaClass.simpleName
        } finally {
            isLoading = false
        }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .widthIn(max = 560.dp)
                .fillMaxWidth(0.95f)
                .wrapContentHeight(),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = Color(0xFF0F172A)),
            border = BorderStroke(1.dp, Color(0xFF2B416E)),
        ) {
            Column(
                modifier = Modifier
                    .verticalScroll(rememberScrollState())
                    .padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = "🎬 试看成品：${title.ifEmpty { bundleFile.nameWithoutExtension }}",
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.5.sp,
                            color = Color(0xFFF1F5F9),
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        val note = (loadedAnim as? PetAnimationEngine.LoadedPetAnimation.FTRuntime)?.note
                            ?: "本地自定义工坊模型包 · 未写游戏"
                        Text(
                            text = note,
                            fontSize = 11.5.sp,
                            color = Color(0xFF94A3B8),
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        IconButton(onClick = { darkBg = !darkBg }) {
                            Icon(
                                if (darkBg) Icons.Default.LightMode else Icons.Default.DarkMode,
                                contentDescription = "切换背景",
                                tint = Color(0xFF93C5FD),
                            )
                        }
                        IconButton(onClick = onDismiss) {
                            Icon(Icons.Default.Close, contentDescription = "关闭", tint = Color(0xFF94A3B8))
                        }
                    }
                }

                when {
                    isLoading -> {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(260.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color(0xFF0A0F1E)),
                            contentAlignment = Alignment.Center,
                        ) {
                            Column(
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(10.dp),
                            ) {
                                CircularProgressIndicator(color = Color(0xFF38BDF8))
                                Text("正在解包成品并解码 ASTC 图集...", fontSize = 12.5.sp, color = Color(0xFF94A3B8))
                            }
                        }
                    }
                    loadError != null -> {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(180.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color(0xFF1F1621))
                                .padding(16.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text("加载失败：$loadError", color = Color(0xFFFCA5A5), fontSize = 12.5.sp)
                        }
                    }
                    loadedAnim is PetAnimationEngine.LoadedPetAnimation.Unsupported -> {
                        Text(
                            (loadedAnim as PetAnimationEngine.LoadedPetAnimation.Unsupported).message,
                            color = Color(0xFFFCA5A5),
                            fontSize = 12.5.sp,
                        )
                    }
                    loadedAnim is PetAnimationEngine.LoadedPetAnimation.FTRuntime -> {
                        FTRuntimePlayerView(
                            anim = loadedAnim as PetAnimationEngine.LoadedPetAnimation.FTRuntime,
                            darkBg = darkBg,
                        )
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(
                        onClick = onDismiss,
                        modifier = Modifier.weight(1f),
                    ) { Text("关闭", fontSize = 12.5.sp) }
                    Button(
                        onClick = {
                            onDismiss()
                            onInstallClick()
                        },
                        enabled = vm.gameValid,
                        modifier = Modifier.weight(1.4f),
                    ) {
                        Icon(Icons.Default.DownloadDone, null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("装入任意精灵", fontSize = 12.5.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun PetVideoTexturePlayer(video: AndroidSkinEngine.PetVideoPreviewInfo) {
    val file = video.mp4File ?: return
    var playing by remember(file.absolutePath) { mutableStateOf(true) }
    var muted by remember(file.absolutePath) { mutableStateOf(false) }
    var mpRef by remember(file.absolutePath) { mutableStateOf<MediaPlayer?>(null) }
    var surfaceRef by remember(file.absolutePath) { mutableStateOf<Surface?>(null) }
    var errMsg by remember(file.absolutePath) { mutableStateOf<String?>(null) }

    val ratio = if (video.width > 0 && video.height > 0) {
        (video.width.toFloat() / video.height.toFloat()).coerceIn(0.6f, 2.2f)
    } else {
        16f / 9f
    }

    DisposableEffect(file.absolutePath) {
        onDispose {
            try { mpRef?.stop() } catch (_: Throwable) {}
            try { mpRef?.release() } catch (_: Throwable) {}
            mpRef = null
            try { surfaceRef?.release() } catch (_: Throwable) {}
            surfaceRef = null
        }
    }

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .aspectRatio(ratio)
                .heightIn(max = 300.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(Color.Black),
            contentAlignment = Alignment.Center,
        ) {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { ctx ->
                    TextureView(ctx).apply {
                        layoutParams = ViewGroup.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.MATCH_PARENT,
                        )
                        surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                            override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
                                try {
                                    val surf = Surface(st)
                                    surfaceRef = surf
                                    val mp = MediaPlayer().apply {
                                        setDataSource(file.absolutePath)
                                        setSurface(surf)
                                        isLooping = true
                                        setOnPreparedListener { player ->
                                            val vol = if (muted) 0f else 1f
                                            player.setVolume(vol, vol)
                                            if (playing) player.start()
                                        }
                                        setOnErrorListener { _, what, extra ->
                                            errMsg = "视频解码异常 ($what/$extra)"
                                            true
                                        }
                                        prepareAsync()
                                    }
                                    mpRef = mp
                                } catch (e: Throwable) {
                                    errMsg = e.message ?: e.javaClass.simpleName
                                }
                            }

                            override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) {}

                            override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
                                try { mpRef?.stop() } catch (_: Throwable) {}
                                try { mpRef?.release() } catch (_: Throwable) {}
                                mpRef = null
                                try { surfaceRef?.release() } catch (_: Throwable) {}
                                surfaceRef = null
                                return true
                            }

                            override fun onSurfaceTextureUpdated(st: SurfaceTexture) {}
                        }
                    }
                },
            )
            if (errMsg != null) {
                Text(errMsg!!, color = Color(0xFFFCA5A5), fontSize = 12.sp, modifier = Modifier.padding(12.dp))
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
                FilledTonalIconButton(
                    onClick = {
                        val mp = mpRef ?: return@FilledTonalIconButton
                        if (playing) {
                            try { mp.pause() } catch (_: Throwable) {}
                            playing = false
                        } else {
                            try { mp.start() } catch (_: Throwable) {}
                            playing = true
                        }
                    },
                ) {
                    Icon(
                        if (playing) Icons.Default.Pause else Icons.Default.PlayArrow,
                        contentDescription = if (playing) "暂停" else "播放",
                    )
                }
                IconButton(
                    onClick = {
                        val mp = mpRef ?: return@IconButton
                        try {
                            mp.seekTo(0)
                            if (!playing) {
                                mp.start()
                                playing = true
                            }
                        } catch (_: Throwable) {}
                    },
                ) {
                    Icon(Icons.Default.Replay, contentDescription = "重播", tint = Color(0xFF93C5FD))
                }
                IconButton(
                    onClick = {
                        muted = !muted
                        val vol = if (muted) 0f else 1f
                        try { mpRef?.setVolume(vol, vol) } catch (_: Throwable) {}
                    },
                ) {
                    Icon(
                        if (muted) Icons.Default.VolumeOff else Icons.Default.VolumeUp,
                        contentDescription = if (muted) "取消静音" else "静音",
                        tint = Color(0xFF93C5FD),
                    )
                }
            }
            Text(
                text = "${video.width}×${video.height} · ${video.durationSec}s" +
                    if (video.speed != 1.0) " · ${video.speed}x" else "",
                fontSize = 11.5.sp,
                color = Color(0xFF94A3B8),
            )
        }
    }
}

@Composable
private fun FTRuntimePlayerView(
    anim: PetAnimationEngine.LoadedPetAnimation.FTRuntime,
    darkBg: Boolean,
) {
    val seqs = anim.clip.sequences
    var selectedIdx by remember(anim.pid) {
        val defIdx = seqs.indexOfFirst { it.name.lowercase() in setOf("standby", "idle", "await") }
        mutableIntStateOf(if (defIdx >= 0) defIdx else 0)
    }
    var playing by remember(anim.pid) { mutableStateOf(true) }
    var speed by remember(anim.pid) { mutableFloatStateOf(1.0f) }
    var framePos by remember(anim.pid, selectedIdx) { mutableFloatStateOf(0f) }
    var zoom by remember(anim.pid) { mutableFloatStateOf(1.0f) }
    var panX by remember(anim.pid) { mutableFloatStateOf(0f) }
    var panY by remember(anim.pid) { mutableFloatStateOf(0f) }

    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val curSeq = seqs.getOrNull(selectedIdx)
    val frameCount = maxOf(1, curSeq?.frames?.size ?: 1)
    val scratch = remember { PetAnimationEngine.FrameRenderScratch() }
    var isExportingZip by remember(anim.pid) { mutableStateOf(false) }
    var exportProgress by remember(anim.pid) { mutableStateOf<Pair<Int, Int>?>(null) }
    var lastZipExport by remember(anim.pid, selectedIdx) { mutableStateOf<PetAnimationEngine.PngZipExportResult?>(null) }
    var exportError by remember(anim.pid, selectedIdx) { mutableStateOf<String?>(null) }

    LaunchedEffect(anim.pid, selectedIdx, playing, speed, frameCount) {
        if (!playing || frameCount <= 1) return@LaunchedEffect
        var lastNs = 0L
        while (true) {
            withFrameNanos { ns ->
                if (lastNs != 0L) {
                    val dt = ((ns - lastNs) / 1_000_000_000.0f).coerceIn(0f, 0.08f)
                    val next = framePos + dt * anim.clip.fps * speed
                    framePos = if (next >= frameCount) next % frameCount else next
                }
                lastNs = ns
            }
        }
    }

    val curFrameIdx = (framePos.toInt()).coerceIn(0, frameCount - 1)

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            items(seqs.indices.toList(), key = { seqs[it].name + "_$it" }) { idx ->
                val s = seqs[idx]
                FilterChip(
                    selected = idx == selectedIdx,
                    onClick = {
                        selectedIdx = idx
                        framePos = 0f
                    },
                    label = { Text("${s.label} (${s.frames.size})", fontSize = 11.5.sp, maxLines = 1) },
                )
            }
        }

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(300.dp)
                .clip(RoundedCornerShape(12.dp))
                .clipToBounds()
                .background(if (darkBg) Color(0xFF090D18) else Color(0xFFE2E8F0))
                .pointerInput(anim.pid) {
                    detectTransformGestures { _, pan, z, _ ->
                        zoom = (zoom * z).coerceIn(0.3f, 4.5f)
                        panX += pan.x
                        panY += pan.y
                    }
                },
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val frames = curSeq?.frames
                val quads = if (frames != null && curFrameIdx in frames.indices) frames[curFrameIdx] else emptyList()
                drawIntoCanvas { canvas ->
                    PetAnimationEngine.drawFrameToCanvas(
                        canvas = canvas.nativeCanvas,
                        canvasW = size.width,
                        canvasH = size.height,
                        atlas = anim.atlasBitmap,
                        clip = anim.clip,
                        quads = quads,
                        zoom = zoom,
                        panX = panX,
                        panY = panY,
                        scratch = scratch,
                    )
                }
            }
            Text(
                text = "第 ${curFrameIdx + 1} / $frameCount 帧 · ${anim.clip.fps.roundToInt()} FPS · 双指缩放/拖拽",
                fontSize = 10.5.sp,
                color = if (darkBg) Color(0xCC94A3B8) else Color(0xCC334155),
                modifier = Modifier
                    .align(Alignment.BottomStart)
                    .padding(horizontal = 10.dp, vertical = 6.dp),
            )
        }

        if (frameCount > 1) {
            Slider(
                value = curFrameIdx.toFloat(),
                onValueChange = {
                    playing = false
                    framePos = it
                },
                valueRange = 0f..(frameCount - 1).toFloat(),
                modifier = Modifier.fillMaxWidth(),
            )
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
                FilledTonalIconButton(onClick = { playing = !playing }) {
                    Icon(
                        if (playing) Icons.Default.Pause else Icons.Default.PlayArrow,
                        contentDescription = if (playing) "暂停" else "播放",
                    )
                }
                IconButton(
                    onClick = {
                        zoom = 1.0f
                        panX = 0f
                        panY = 0f
                    },
                ) {
                    Icon(Icons.Default.CenterFocusStrong, contentDescription = "重置视角", tint = Color(0xFF93C5FD))
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                listOf(0.5f, 1.0f, 1.5f, 2.0f).forEach { spd ->
                    val label = if (spd == 1.0f || spd == 2.0f) "${spd.toInt()}x" else "${spd}x"
                    FilterChip(
                        selected = kotlin.math.abs(speed - spd) < 0.05f,
                        onClick = { speed = spd },
                        label = { Text(label, fontSize = 11.sp, maxLines = 1) },
                    )
                }
            }
        }

        // Export transparent PNG sequence .zip section
        Surface(
            color = Color(0xFF131D33),
            shape = RoundedCornerShape(10.dp),
            border = BorderStroke(1.dp, Color(0xFF233659)),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(
                modifier = Modifier.padding(10.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    FilledTonalButton(
                        onClick = {
                            val seq = curSeq ?: return@FilledTonalButton
                            if (isExportingZip) return@FilledTonalButton
                            isExportingZip = true
                            exportError = null
                            exportProgress = 0 to seq.frames.size
                            scope.launch {
                                try {
                                    val result = withContext(Dispatchers.IO) {
                                        PetAnimationEngine.exportFTRuntimeSequencePngZip(
                                            context = ctx,
                                            anim = anim,
                                            seq = seq,
                                            canvasSizePx = 512,
                                            onProgress = { done, total ->
                                                scope.launch(Dispatchers.Main.immediate) {
                                                    exportProgress = done to total
                                                }
                                            },
                                        )
                                    }
                                    lastZipExport = result
                                } catch (e: Throwable) {
                                    exportError = e.message ?: e.javaClass.simpleName
                                } finally {
                                    isExportingZip = false
                                    exportProgress = null
                                }
                            }
                        },
                        enabled = !isExportingZip && curSeq != null && curSeq.frames.isNotEmpty(),
                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp),
                        modifier = Modifier.weight(1f),
                    ) {
                        if (isExportingZip) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(14.dp),
                                strokeWidth = 2.dp,
                            )
                            Spacer(Modifier.width(6.dp))
                            val p = exportProgress
                            Text(
                                if (p != null) "导出中 ${p.first}/${p.second} 帧..." else "正在打包 PNG 序列...",
                                fontSize = 11.5.sp,
                                maxLines = 1,
                            )
                        } else {
                            Text("📦 导出透明 PNG 序列 .zip", fontSize = 12.sp, maxLines = 1)
                        }
                    }

                    val exported = lastZipExport
                    if (exported != null && !isExportingZip) {
                        OutlinedButton(
                            onClick = {
                                try {
                                    val uri = FileProvider.getUriForFile(
                                        ctx,
                                        "${ctx.packageName}.fileprovider",
                                        exported.shareFile,
                                    )
                                    val shareIntent = Intent(Intent.ACTION_SEND).apply {
                                        type = "application/zip"
                                        putExtra(Intent.EXTRA_STREAM, uri)
                                        putExtra(
                                            Intent.EXTRA_SUBJECT,
                                            "${anim.name}_${curSeq?.label ?: "anim"}_PNG序列.zip",
                                        )
                                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                    }
                                    ctx.startActivity(Intent.createChooser(shareIntent, "分享透明 PNG 序列 .zip"))
                                } catch (e: Throwable) {
                                    exportError = "拉起系统分享失败：${e.message ?: e.javaClass.simpleName}"
                                }
                            },
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                        ) {
                            Icon(Icons.Default.Share, null, modifier = Modifier.size(15.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("分享", fontSize = 11.5.sp, maxLines = 1)
                        }
                    }
                }

                val exported = lastZipExport
                if (exported != null) {
                    val sizeText = if (exported.sizeBytes >= 1024 * 1024) {
                        "%.2f MB".format(exported.sizeBytes / (1024.0 * 1024.0))
                    } else {
                        "%.0f KB".format(exported.sizeBytes / 1024.0)
                    }
                    Text(
                        text = "已保存至 ${exported.relativeLabel}（${exported.frameCount} 帧 + meta.json · $sizeText）",
                        fontSize = 10.5.sp,
                        color = Color(0xFF86EFAC),
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                if (exportError != null) {
                    Text(
                        text = "导出失败：$exportError",
                        fontSize = 11.sp,
                        color = Color(0xFFFCA5A5),
                    )
                }
            }
        }
    }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun Spine4WebPlayerView(
    anim: PetAnimationEngine.LoadedPetAnimation.Spine4,
    darkBg: Boolean,
) {
    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var animSpecs by remember(anim.pid, anim.animations.size) {
        mutableStateOf(anim.animations)
    }
    var curAnim by remember(anim.pid) {
        mutableStateOf(anim.animations.firstOrNull()?.name ?: "")
    }
    var playing by remember(anim.pid) { mutableStateOf(true) }
    var speed by remember(anim.pid) { mutableFloatStateOf(1.0f) }
    var webErr by remember(anim.pid) { mutableStateOf<String?>(null) }
    var pageLoaded by remember(anim.pid) { mutableStateOf(false) }

    val curAnimData by rememberUpdatedState(anim)

    fun specToJsonObject(s: PetAnimationEngine.SpineAnimSpec): JSONObject = JSONObject().apply {
        put("name", s.name)
        put("label", s.label)
        put("mainAnim", s.mainAnim)
        put("mainAfter", s.mainAfter)
        put("companionId", s.companionId)
        put("companionAnim", s.companionAnim)
    }

    DisposableEffect(Unit) {
        onDispose {
            webViewRef?.let { wv ->
                wv.stopLoading()
                wv.removeJavascriptInterface("AndroidBridge")
                wv.destroy()
            }
            webViewRef = null
        }
    }

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (animSpecs.isNotEmpty()) {
            LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                items(animSpecs.indices.toList(), key = { "${animSpecs[it].name}_$it" }) { idx ->
                    val spec = animSpecs[idx]
                    val isCombo = spec.companionId.isNotEmpty() && spec.companionAnim.isNotEmpty()
                    FilterChip(
                        selected = spec.name == curAnim,
                        onClick = {
                            curAnim = spec.name
                            val jsObj = specToJsonObject(spec)
                                .toString()
                                .replace("\u2028", "\\u2028")
                                .replace("\u2029", "\\u2029")
                            webViewRef?.evaluateJavascript(
                                "window.SeerSpine && window.SeerSpine.setAnimSpec($jsObj)",
                                null,
                            )
                        },
                        label = {
                            Text(
                                text = if (isCombo) "✨ ${spec.label}" else spec.label,
                                fontSize = 11.5.sp,
                                maxLines = 1,
                            )
                        },
                    )
                }
            }
        }

        val bgColorInt = if (darkBg) 0xFF090D18.toInt() else 0xFFE2E8F0.toInt()

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(300.dp)
                .clip(RoundedCornerShape(12.dp))
                .background(if (darkBg) Color(0xFF090D18) else Color(0xFFE2E8F0)),
        ) {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { context ->
                    WebView(context).apply {
                        layoutParams = ViewGroup.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.MATCH_PARENT,
                        )
                        setBackgroundColor(bgColorInt)
                        settings.javaScriptEnabled = true
                        settings.domStorageEnabled = false
                        settings.allowFileAccess = true
                        settings.mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW

                        webChromeClient = object : WebChromeClient() {
                            override fun onConsoleMessage(cm: ConsoleMessage?): Boolean {
                                if (cm != null) {
                                    android.util.Log.d(
                                        "SeerSkinSpine",
                                        "${cm.messageLevel()}: ${cm.message()} (${cm.sourceId()}:${cm.lineNumber()})",
                                    )
                                }
                                return true
                            }
                        }

                        addJavascriptInterface(
                            object {
                                @JavascriptInterface
                                fun onLoaded(jsonAnims: String, picked: String) {
                                    val rawList = try {
                                        val arr = JSONArray(jsonAnims)
                                        (0 until arr.length()).map { arr.getString(it) }
                                    } catch (_: Throwable) {
                                        emptyList()
                                    }
                                    post {
                                        if (animSpecs.isEmpty() && rawList.isNotEmpty()) {
                                            animSpecs = rawList.map { aname ->
                                                PetAnimationEngine.SpineAnimSpec(
                                                    name = aname,
                                                    label = PetAnimationEngine.mapSequenceLabel(aname),
                                                    mainAnim = aname,
                                                )
                                            }
                                        }
                                        if (picked.isNotEmpty()) {
                                            curAnim = picked
                                        } else if (curAnim.isEmpty() && animSpecs.isNotEmpty()) {
                                            curAnim = animSpecs.first().name
                                        }
                                        pageLoaded = true
                                    }
                                }

                                @JavascriptInterface
                                fun onError(msg: String) {
                                    android.util.Log.e("SeerSkinSpine", "onError: $msg")
                                    post { webErr = msg }
                                }
                            },
                            "AndroidBridge",
                        )

                        webViewClient = object : WebViewClient() {
                            override fun shouldInterceptRequest(
                                view: WebView?,
                                request: WebResourceRequest?,
                            ): WebResourceResponse? {
                                val uri = request?.url ?: return null
                                if (uri.host != "seerskin.local") return null
                                val path = uri.encodedPath ?: return null
                                val d = curAnimData
                                val hdrs = mapOf(
                                    "Access-Control-Allow-Origin" to "*",
                                    "Cache-Control" to "no-store",
                                )
                                return when {
                                    path == "/spine_viewer.html" -> try {
                                        WebResourceResponse(
                                            "text/html",
                                            "utf-8",
                                            200,
                                            "OK",
                                            hdrs,
                                            context.assets.open("spine_viewer/spine_viewer.html"),
                                        )
                                    } catch (_: Throwable) {
                                        null
                                    }
                                    path == "/spine-webgl-4.0.js" -> try {
                                        WebResourceResponse(
                                            "application/javascript",
                                            "utf-8",
                                            200,
                                            "OK",
                                            hdrs,
                                            context.assets.open("spine_viewer/spine-webgl-4.0.js"),
                                        )
                                    } catch (_: Throwable) {
                                        null
                                    }
                                    path == "/meta" -> {
                                        val metaJson = JSONObject().apply {
                                            put("animations", JSONArray().apply {
                                                for (s in d.animations) put(specToJsonObject(s))
                                            })
                                            put("companions", JSONArray().apply {
                                                for (c in d.companions) {
                                                    put(JSONObject().apply {
                                                        put("id", c.id)
                                                        put("bundleName", c.bundleName)
                                                        put("pages", JSONArray(c.pagePngs.keys.toList()))
                                                    })
                                                }
                                            })
                                        }.toString()
                                        WebResourceResponse(
                                            "application/json",
                                            "utf-8",
                                            200,
                                            "OK",
                                            hdrs,
                                            ByteArrayInputStream(metaJson.toByteArray(Charsets.UTF_8)),
                                        )
                                    }
                                    path == "/skel" -> WebResourceResponse(
                                        "application/octet-stream",
                                        null,
                                        200,
                                        "OK",
                                        hdrs,
                                        ByteArrayInputStream(d.skelBytes),
                                    )
                                    path == "/atlas" -> WebResourceResponse(
                                        "text/plain",
                                        "utf-8",
                                        200,
                                        "OK",
                                        hdrs,
                                        ByteArrayInputStream(d.atlasText.toByteArray(Charsets.UTF_8)),
                                    )
                                    path.startsWith("/tex/") -> {
                                        val pn = URLDecoder.decode(path.removePrefix("/tex/"), "UTF-8")
                                        val png = d.pagePngs[pn]
                                            ?: d.pagePngs.entries.firstOrNull { it.key.equals(pn, ignoreCase = true) }?.value
                                        if (png != null) {
                                            WebResourceResponse("image/png", null, 200, "OK", hdrs, ByteArrayInputStream(png))
                                        } else {
                                            android.util.Log.w("SeerSkinSpine", "Missing spine tex page: $pn (have ${d.pagePngs.keys})")
                                            WebResourceResponse("text/plain", "utf-8", 404, "Not Found", hdrs, ByteArrayInputStream(ByteArray(0)))
                                        }
                                    }
                                    path.startsWith("/comp/") -> {
                                        val rest = path.removePrefix("/comp/")
                                        val slash = rest.indexOf('/')
                                        if (slash <= 0) {
                                            return WebResourceResponse("text/plain", "utf-8", 404, "Not Found", hdrs, ByteArrayInputStream(ByteArray(0)))
                                        }
                                        val cid = URLDecoder.decode(rest.substring(0, slash), "UTF-8")
                                        val sub = rest.substring(slash)
                                        val comp = d.companions.firstOrNull { it.id == cid }
                                            ?: return WebResourceResponse("text/plain", "utf-8", 404, "Not Found", hdrs, ByteArrayInputStream(ByteArray(0)))
                                        when {
                                            sub == "/skel" -> WebResourceResponse(
                                                "application/octet-stream",
                                                null,
                                                200,
                                                "OK",
                                                hdrs,
                                                ByteArrayInputStream(comp.skelBytes),
                                            )
                                            sub == "/atlas" -> WebResourceResponse(
                                                "text/plain",
                                                "utf-8",
                                                200,
                                                "OK",
                                                hdrs,
                                                ByteArrayInputStream(comp.atlasText.toByteArray(Charsets.UTF_8)),
                                            )
                                            sub.startsWith("/tex/") -> {
                                                val pn = URLDecoder.decode(sub.removePrefix("/tex/"), "UTF-8")
                                                val png = comp.pagePngs[pn]
                                                    ?: comp.pagePngs.entries.firstOrNull { it.key.equals(pn, ignoreCase = true) }?.value
                                                if (png != null) {
                                                    WebResourceResponse("image/png", null, 200, "OK", hdrs, ByteArrayInputStream(png))
                                                } else {
                                                    android.util.Log.w("SeerSkinSpine", "Missing companion($cid) tex page: $pn")
                                                    WebResourceResponse("text/plain", "utf-8", 404, "Not Found", hdrs, ByteArrayInputStream(ByteArray(0)))
                                                }
                                            }
                                            else -> WebResourceResponse("text/plain", "utf-8", 404, "Not Found", hdrs, ByteArrayInputStream(ByteArray(0)))
                                        }
                                    }
                                    else -> null
                                }
                            }
                        }

                        val multiFlag = if (anim.companions.isNotEmpty() || anim.animations.isNotEmpty()) "&multi=1" else ""
                        loadUrl("https://seerskin.local/spine_viewer.html?pid=${anim.pid}$multiFlag")
                        webViewRef = this
                    }
                },
                update = { wv ->
                    wv.setBackgroundColor(bgColorInt)
                    if (pageLoaded) {
                        wv.evaluateJavascript("window.SeerSpine && window.SeerSpine.setBg($darkBg)", null)
                    }
                },
            )
            if (webErr != null) {
                Box(Modifier.fillMaxSize().padding(14.dp), contentAlignment = Alignment.Center) {
                    Text("Spine WebGL 加载异常：$webErr", color = Color(0xFFFCA5A5), fontSize = 12.sp)
                }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
                FilledTonalIconButton(
                    onClick = {
                        playing = !playing
                        webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setPlaying($playing)", null)
                    },
                ) {
                    Icon(
                        if (playing) Icons.Default.Pause else Icons.Default.PlayArrow,
                        contentDescription = if (playing) "暂停" else "播放",
                    )
                }
                IconButton(
                    onClick = {
                        webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.resetView()", null)
                    },
                ) {
                    Icon(Icons.Default.CenterFocusStrong, contentDescription = "重置视角", tint = Color(0xFF93C5FD))
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                listOf(0.5f, 1.0f, 1.5f, 2.0f).forEach { spd ->
                    val label = if (spd == 1.0f || spd == 2.0f) "${spd.toInt()}x" else "${spd}x"
                    FilterChip(
                        selected = kotlin.math.abs(speed - spd) < 0.05f,
                        onClick = {
                            speed = spd
                            webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setSpeed($spd)", null)
                        },
                        label = { Text(label, fontSize = 11.sp, maxLines = 1) },
                    )
                }
            }
        }
    }
}
