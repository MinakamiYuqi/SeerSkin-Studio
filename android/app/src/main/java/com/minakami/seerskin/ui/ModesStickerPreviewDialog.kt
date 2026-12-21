package com.minakami.seerskin.ui

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.minakami.seerskin.core.ModesEngine
import com.minakami.seerskin.core.ModesTables
import com.minakami.seerskin.core.TransparentGifEncoder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.net.URLDecoder
import java.net.URLEncoder
import java.util.Collections

/**
 * Reusable Spine 4.0 Live Preview + Transparent Animated GIF / PNG Sticker Exporter Dialog.
 * Used by Somua (Master 9-part DIY & 73 Tuanzi) and AutoCard (24 LittleHeroes & 52 Roles).
 * Exports crisp transparent stickers straight to Android Gallery (`Pictures/SeerSkinStudio/`)
 * with one-tap Share Intent for QQ/WeChat groups!
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun ModesStickerPreviewDialog(
    payload: ModesEngine.SpinePreviewPayload,
    isMasterSomua: Boolean = false,
    onDismiss: () -> Unit,
    onSavedToGallery: (String) -> Unit = {},
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()

    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var animNames by remember(payload.key) { mutableStateOf<List<String>>(emptyList()) }
    var curAnim by remember(payload.key) { mutableStateOf(payload.defaultAnim) }
    var curExpr by remember(payload.key) { mutableStateOf(payload.defaultExpr) }
    var playing by remember(payload.key) { mutableStateOf(true) }
    var darkBg by remember { mutableStateOf(true) }
    var pageLoaded by remember(payload.key) { mutableStateOf(false) }
    var webErr by remember(payload.key) { mutableStateOf<String?>(null) }

    // Sticker export controls
    var bubbleText by remember(payload.key) { mutableStateOf("") }
    var exportSize by remember { mutableIntStateOf(320) }
    var exportFps by remember { mutableIntStateOf(14) }
    var isExporting by remember { mutableStateOf(false) }
    var exportStatus by remember { mutableStateOf("") }
    var lastSaved by remember { mutableStateOf<TransparentGifEncoder.SavedStickerResult?>(null) }

    val capturedFrames = remember(payload.key) { Collections.synchronizedList(ArrayList<Bitmap>()) }
    val curPayload by rememberUpdatedState(payload)
    val curBubble by rememberUpdatedState(bubbleText)

    DisposableEffect(Unit) {
        onDispose {
            synchronized(capturedFrames) {
                capturedFrames.forEach { if (!it.isRecycled) it.recycle() }
                capturedFrames.clear()
            }
            webViewRef?.let { wv ->
                wv.stopLoading()
                wv.removeJavascriptInterface("AndroidBridge")
                wv.destroy()
            }
            webViewRef = null
        }
    }

    // Separate action vs expression tracks for Master Somua
    val actionList = remember(animNames, isMasterSomua) {
        if (isMasterSomua) {
            val exprSet = ModesTables.MASTER_EXPR_META.map { it.first }.toSet()
            animNames.filter { it !in exprSet }.ifEmpty { animNames }
        } else animNames
    }
    val exprList = remember(animNames, isMasterSomua) {
        if (isMasterSomua) {
            val exprSet = ModesTables.MASTER_EXPR_META.map { it.first }.toSet()
            animNames.filter { it in exprSet }
        } else emptyList()
    }

    Dialog(
        onDismissRequest = { if (!isExporting) onDismiss() },
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier
                .fillMaxWidth(0.95f)
                .fillMaxHeight(0.90f),
            shape = RoundedCornerShape(18.dp),
            color = Color(0xFF0F172A),
            tonalElevation = 8.dp,
        ) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                // Header
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = payload.title,
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.5.sp,
                            color = TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = "Spine 4.0 实时预览 · 支持透明动图 GIF / PNG 一键存相册发群",
                            fontSize = 11.sp,
                            color = TextSec,
                        )
                    }
                    Row {
                        IconButton(onClick = { darkBg = !darkBg }) {
                            Icon(
                                if (darkBg) Icons.Default.LightMode else Icons.Default.DarkMode,
                                contentDescription = "切换背景",
                                tint = AccentBlue,
                            )
                        }
                        IconButton(onClick = { if (!isExporting) onDismiss() }) {
                            Icon(Icons.Default.Close, contentDescription = "关闭", tint = TextSec)
                        }
                    }
                }

                // Action selector chips
                if (actionList.isNotEmpty()) {
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        items(actionList, key = { it }) { aname ->
                            val lbl = ModesTables.MASTER_ACTION_META.firstOrNull { it.first == aname }?.second
                                ?: ModesTables.TUANZI_ANIM_LABELS[aname]
                                ?: ModesTables.LH_ANIM_LABELS[aname]
                                ?: aname
                            FilterChip(
                                selected = aname == curAnim,
                                onClick = {
                                    curAnim = aname
                                    val esc = aname.replace("\\", "\\\\").replace("'", "\\'")
                                    webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setAnim('$esc')", null)
                                },
                                label = { Text(lbl, fontSize = 11.5.sp, maxLines = 1) },
                            )
                        }
                    }
                }

                // Expression overlay chips (Master Somua)
                if (exprList.isNotEmpty()) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("表情:", fontSize = 11.5.sp, color = TextSec)
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            items(exprList, key = { it }) { ename ->
                                val lbl = ModesTables.MASTER_EXPR_META.firstOrNull { it.first == ename }?.second ?: ename
                                FilterChip(
                                    selected = ename == curExpr,
                                    onClick = {
                                        curExpr = ename
                                        val esc = ename.replace("\\", "\\\\").replace("'", "\\'")
                                        webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setTrack1Anim('$esc')", null)
                                    },
                                    label = { Text(lbl, fontSize = 11.sp, maxLines = 1) },
                                )
                            }
                        }
                    }
                }

                // WebGL Spine Stage
                val bgColorInt = if (darkBg) 0xFF090D18.toInt() else 0xFFE2E8F0.toInt()
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(270.dp)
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
                                    override fun onConsoleMessage(cm: ConsoleMessage?): Boolean = true
                                }

                                addJavascriptInterface(
                                    object {
                                        @JavascriptInterface
                                        fun onLoaded(jsonAnims: String, picked: String) {
                                            val list = try {
                                                val arr = JSONArray(jsonAnims)
                                                (0 until arr.length()).map { arr.getString(it) }
                                            } catch (_: Throwable) {
                                                emptyList()
                                            }
                                            post {
                                                animNames = list
                                                curAnim = picked
                                                pageLoaded = true
                                            }
                                        }

                                        @JavascriptInterface
                                        fun onError(msg: String) {
                                            post { webErr = msg }
                                        }

                                        @JavascriptInterface
                                        fun onExportFrame(idx: Int, total: Int, b64Png: String) {
                                            try {
                                                val bytes = Base64.decode(b64Png, Base64.DEFAULT)
                                                val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                                                if (bmp != null) {
                                                    val finalBmp = if (curBubble.isNotBlank()) {
                                                        val b2 = TransparentGifEncoder.overlaySpeechBubble(bmp, curBubble)
                                                        if (b2 !== bmp) bmp.recycle()
                                                        b2
                                                    } else bmp
                                                    synchronized(capturedFrames) {
                                                        if (idx == 0) {
                                                            capturedFrames.forEach { if (!it.isRecycled) it.recycle() }
                                                            capturedFrames.clear()
                                                        }
                                                        capturedFrames.add(finalBmp)
                                                    }
                                                }
                                                post { exportStatus = "正在抓取透明帧 ${idx + 1}/$total..." }
                                            } catch (e: Throwable) {
                                                post {
                                                    isExporting = false
                                                    exportStatus = "帧解码失败: ${e.message}"
                                                }
                                            }
                                        }

                                        @JavascriptInterface
                                        fun onExportDone(mode: String, fpsVal: Int) {
                                            post { exportStatus = if (mode == "gif") "正在编码透明循环 GIF 并存入相册..." else "正在保存透明 PNG 到相册..." }
                                            scope.launch(Dispatchers.IO) {
                                                try {
                                                    val framesCopy = synchronized(capturedFrames) { capturedFrames.toList() }
                                                    require(framesCopy.isNotEmpty()) { "未捕获到有效画面帧" }
                                                    val isGif = mode == "gif"
                                                    val outBytes = if (isGif) {
                                                        TransparentGifEncoder.encodeTransparentGif(framesCopy, fps = fpsVal)
                                                    } else {
                                                        ByteArrayOutputStream().also {
                                                            framesCopy[0].compress(Bitmap.CompressFormat.PNG, 100, it)
                                                        }.toByteArray()
                                                    }
                                                    val prefix = "${curPayload.title}_${curAnim}".take(22)
                                                    val saved = TransparentGifEncoder.saveStickerToGallery(
                                                        context = ctx,
                                                        bytes = outBytes,
                                                        prefix = prefix,
                                                        isGif = isGif,
                                                        frameCount = framesCopy.size,
                                                    )
                                                    withContext(Dispatchers.Main) {
                                                        lastSaved = saved
                                                        isExporting = false
                                                        exportStatus = "✅ 已存相册：${saved.displayName} (${saved.sizeBytes / 1024} KB)"
                                                        onSavedToGallery(exportStatus)
                                                    }
                                                } catch (e: Throwable) {
                                                    withContext(Dispatchers.Main) {
                                                        isExporting = false
                                                        exportStatus = "❌ 导出失败：${e.message}"
                                                    }
                                                } finally {
                                                    synchronized(capturedFrames) {
                                                        capturedFrames.forEach { if (!it.isRecycled) it.recycle() }
                                                        capturedFrames.clear()
                                                    }
                                                }
                                            }
                                        }

                                        @JavascriptInterface
                                        fun onExportError(msg: String) {
                                            post {
                                                isExporting = false
                                                exportStatus = "❌ 录制失败：$msg"
                                            }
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
                                        val d = curPayload
                                        val hdrs = mapOf(
                                            "Access-Control-Allow-Origin" to "*",
                                            "Cache-Control" to "no-store",
                                        )
                                        return when {
                                            path == "/spine_viewer.html" -> WebResourceResponse(
                                                "text/html", "utf-8", 200, "OK", hdrs,
                                                context.assets.open("spine_viewer/spine_viewer.html"),
                                            )
                                            path == "/spine-webgl-4.0.js" -> WebResourceResponse(
                                                "application/javascript", "utf-8", 200, "OK", hdrs,
                                                context.assets.open("spine_viewer/spine-webgl-4.0.js"),
                                            )
                                            path == "/skel" -> WebResourceResponse(
                                                "application/octet-stream", null, 200, "OK", hdrs,
                                                ByteArrayInputStream(d.skelBytes),
                                            )
                                            path == "/atlas" -> WebResourceResponse(
                                                "text/plain", "utf-8", 200, "OK", hdrs,
                                                ByteArrayInputStream(d.atlasText.toByteArray(Charsets.UTF_8)),
                                            )
                                            path.startsWith("/tex/") -> {
                                                val pn = URLDecoder.decode(path.removePrefix("/tex/"), "UTF-8")
                                                val png = d.pageLoader(pn)
                                                if (png != null) {
                                                    WebResourceResponse("image/png", null, 200, "OK", hdrs, ByteArrayInputStream(png))
                                                } else {
                                                    WebResourceResponse("text/plain", "utf-8", 404, "Not Found", hdrs, ByteArrayInputStream(ByteArray(0)))
                                                }
                                            }
                                            else -> null
                                        }
                                    }
                                }

                                val qs = buildString {
                                    append("pid=").append(URLEncoder.encode(payload.key, "UTF-8"))
                                    if (isMasterSomua) append("&lazy=1")
                                    if (payload.defaultAnim.isNotEmpty()) {
                                        append("&anim=").append(URLEncoder.encode(payload.defaultAnim, "UTF-8"))
                                    }
                                    if (payload.defaultExpr.isNotEmpty()) {
                                        append("&expr=").append(URLEncoder.encode(payload.defaultExpr, "UTF-8"))
                                    }
                                    if (payload.initialSkins.isNotEmpty()) {
                                        val j = JSONArray(payload.initialSkins).toString()
                                        append("&skins=").append(URLEncoder.encode(j, "UTF-8"))
                                    }
                                }
                                loadUrl("https://seerskin.local/spine_viewer.html?$qs")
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
                            Text("渲染异常：$webErr", color = AccentRose, fontSize = 12.sp)
                        }
                    }
                }

                // Playback controls
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                        FilledTonalIconButton(
                            onClick = {
                                playing = !playing
                                webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setPlaying($playing)", null)
                            },
                        ) {
                            Icon(if (playing) Icons.Default.Pause else Icons.Default.PlayArrow, null)
                        }
                        IconButton(
                            onClick = {
                                webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.resetView()", null)
                            },
                        ) {
                            Icon(Icons.Default.CenterFocusStrong, contentDescription = "重置视角", tint = AccentBlue)
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        listOf(256, 320, 400).forEach { sz ->
                            FilterChip(
                                selected = exportSize == sz,
                                onClick = { exportSize = sz },
                                label = { Text("${sz}px", fontSize = 10.5.sp) },
                            )
                        }
                    }
                }

                // Sticker Export Card (Transparent GIF / PNG -> Gallery + Share)
                Surface(
                    shape = RoundedCornerShape(12.dp),
                    color = BgCard,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            "🎨 表情包导出（纯透明底 · 自动存入手机相册）",
                            fontWeight = FontWeight.Bold,
                            fontSize = 13.sp,
                            color = TextPrimary,
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            OutlinedTextField(
                                value = bubbleText,
                                onValueChange = { bubbleText = it },
                                modifier = Modifier.weight(1f),
                                singleLine = true,
                                placeholder = { Text("可选聊天气泡文字（留空则纯角色）", fontSize = 11.5.sp) },
                                textStyle = LocalTextStyle.current.copy(fontSize = 12.5.sp),
                            )
                            if (payload.randomLines.isNotEmpty()) {
                                FilledTonalButton(
                                    onClick = { bubbleText = payload.randomLines.random() },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp),
                                ) {
                                    Text("🎲 随机", fontSize = 11.5.sp)
                                }
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text("帧率:", fontSize = 11.5.sp, color = TextSec)
                            listOf(10, 14, 18).forEach { f ->
                                FilterChip(
                                    selected = exportFps == f,
                                    onClick = { exportFps = f },
                                    label = { Text("${f} FPS", fontSize = 11.sp) },
                                )
                            }
                        }

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Button(
                                modifier = Modifier.weight(1f),
                                enabled = pageLoaded && !isExporting,
                                onClick = {
                                    isExporting = true
                                    lastSaved = null
                                    exportStatus = "准备录制透明循环 GIF..."
                                    webViewRef?.evaluateJavascript(
                                        "window.SeerSpine && window.SeerSpine.captureSticker('gif', $exportSize, $exportFps, 2.2)",
                                        null,
                                    )
                                },
                            ) {
                                Text(if (isExporting) "导出中..." else "🎞️ 存透明 GIF", fontSize = 12.sp)
                            }
                            OutlinedButton(
                                modifier = Modifier.weight(1f),
                                enabled = pageLoaded && !isExporting,
                                onClick = {
                                    isExporting = true
                                    lastSaved = null
                                    exportStatus = "正在抓取透明 PNG..."
                                    webViewRef?.evaluateJavascript(
                                        "window.SeerSpine && window.SeerSpine.captureSticker('png', $exportSize, $exportFps, 1.0)",
                                        null,
                                    )
                                },
                            ) {
                                Text("🖼️ 存透明 PNG", fontSize = 12.sp)
                            }
                        }

                        if (exportStatus.isNotEmpty()) {
                            Text(
                                text = exportStatus,
                                fontSize = 11.5.sp,
                                color = if (exportStatus.startsWith("✅")) AccentEmerald
                                else if (exportStatus.startsWith("❌")) AccentRose
                                else AccentBlue,
                            )
                        }

                        lastSaved?.let { saved ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(
                                    text = "路径: ${saved.galleryPath}",
                                    fontSize = 10.5.sp,
                                    color = TextSec,
                                    modifier = Modifier.weight(1f),
                                    maxLines = 2,
                                )
                                Spacer(Modifier.width(8.dp))
                                FilledTonalButton(
                                    onClick = {
                                        try {
                                            val share = TransparentGifEncoder.buildShareIntent(ctx, saved)
                                            ctx.startActivity(android.content.Intent.createChooser(share, "发送表情包到 QQ / 微信"))
                                        } catch (_: Throwable) {}
                                    },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                                ) {
                                    Icon(Icons.Default.Share, null, modifier = Modifier.size(15.dp))
                                    Spacer(Modifier.width(4.dp))
                                    Text("发给群友", fontSize = 11.5.sp)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * Compact embedded Spine 4.0 live stage for Master Somua 9-part DIY.
 * Stays pinned at the top of the DIY screen and updates parts/action/expression in real time
 * via JS `setCombinedSkins` / `setAnim` / `setTrack1Anim` without reloading the WebView.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun EmbeddedMasterSomuaStage(
    meta: ModesEngine.MasterSomuaMeta,
    pageLoader: (String) -> ByteArray?,
    skinNames: List<String>,
    curAnim: String,
    curExpr: String,
    onOpenExportDialog: () -> Unit,
    modifier: Modifier = Modifier,
) {
    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var pageLoaded by remember { mutableStateOf(false) }
    var darkBg by remember { mutableStateOf(true) }
    var webErr by remember { mutableStateOf<String?>(null) }
    val curMeta by rememberUpdatedState(meta)
    val curLoader by rememberUpdatedState(pageLoader)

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

    // Live-sync 9 parts without reloading the WebView
    LaunchedEffect(pageLoaded, skinNames) {
        if (!pageLoaded) return@LaunchedEffect
        val json = JSONArray(skinNames).toString()
        val esc = json.replace("\\", "\\\\").replace("'", "\\'")
        webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setCombinedSkins(JSON.parse('$esc'))", null)
    }

    LaunchedEffect(pageLoaded, curAnim) {
        if (!pageLoaded || curAnim.isEmpty()) return@LaunchedEffect
        val esc = curAnim.replace("\\", "\\\\").replace("'", "\\'")
        webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setAnim('$esc')", null)
    }

    LaunchedEffect(pageLoaded, curExpr) {
        if (!pageLoaded || curExpr.isEmpty()) return@LaunchedEffect
        val esc = curExpr.replace("\\", "\\\\").replace("'", "\\'")
        webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.setTrack1Anim('$esc')", null)
    }

    val bgColorInt = if (darkBg) 0xFF090D18.toInt() else 0xFFE2E8F0.toInt()
    Box(
        modifier = modifier
            .fillMaxWidth()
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
                        override fun onConsoleMessage(cm: ConsoleMessage?): Boolean = true
                    }

                    addJavascriptInterface(
                        object {
                            @JavascriptInterface
                            fun onLoaded(jsonAnims: String, picked: String) {
                                post { pageLoaded = true }
                            }

                            @JavascriptInterface
                            fun onError(msg: String) {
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
                            val hdrs = mapOf(
                                "Access-Control-Allow-Origin" to "*",
                                "Cache-Control" to "no-store",
                            )
                            return when {
                                path == "/spine_viewer.html" -> WebResourceResponse(
                                    "text/html", "utf-8", 200, "OK", hdrs,
                                    context.assets.open("spine_viewer/spine_viewer.html"),
                                )
                                path == "/spine-webgl-4.0.js" -> WebResourceResponse(
                                    "application/javascript", "utf-8", 200, "OK", hdrs,
                                    context.assets.open("spine_viewer/spine-webgl-4.0.js"),
                                )
                                path == "/skel" -> WebResourceResponse(
                                    "application/octet-stream", null, 200, "OK", hdrs,
                                    ByteArrayInputStream(curMeta.skelBytes),
                                )
                                path == "/atlas" -> WebResourceResponse(
                                    "text/plain", "utf-8", 200, "OK", hdrs,
                                    ByteArrayInputStream(curMeta.atlasText.toByteArray(Charsets.UTF_8)),
                                )
                                path.startsWith("/tex/") -> {
                                    val pn = URLDecoder.decode(path.removePrefix("/tex/"), "UTF-8")
                                    val png = curLoader(pn)
                                    if (png != null) {
                                        WebResourceResponse("image/png", null, 200, "OK", hdrs, ByteArrayInputStream(png))
                                    } else {
                                        WebResourceResponse("text/plain", "utf-8", 404, "Not Found", hdrs, ByteArrayInputStream(ByteArray(0)))
                                    }
                                }
                                else -> null
                            }
                        }
                    }

                    val qs = buildString {
                        append("pid=master_diy_live&lazy=1")
                        if (curAnim.isNotEmpty()) append("&anim=").append(URLEncoder.encode(curAnim, "UTF-8"))
                        if (curExpr.isNotEmpty()) append("&expr=").append(URLEncoder.encode(curExpr, "UTF-8"))
                        if (skinNames.isNotEmpty()) {
                            append("&skins=").append(URLEncoder.encode(JSONArray(skinNames).toString(), "UTF-8"))
                        }
                    }
                    loadUrl("https://seerskin.local/spine_viewer.html?$qs")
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

        // Overlay quick buttons (bg toggle / reset view / full GIF export dialog)
        Row(
            modifier = Modifier
                .align(Alignment.TopEnd)
                .padding(6.dp),
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = Color(0xAA0F172A),
            ) {
                IconButton(
                    onClick = { darkBg = !darkBg },
                    modifier = Modifier.size(30.dp),
                ) {
                    Icon(
                        if (darkBg) Icons.Default.LightMode else Icons.Default.DarkMode,
                        contentDescription = "切换背景",
                        tint = AccentBlue,
                        modifier = Modifier.size(16.dp),
                    )
                }
            }
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = Color(0xAA0F172A),
            ) {
                IconButton(
                    onClick = { webViewRef?.evaluateJavascript("window.SeerSpine && window.SeerSpine.resetView()", null) },
                    modifier = Modifier.size(30.dp),
                ) {
                    Icon(
                        Icons.Default.CenterFocusStrong,
                        contentDescription = "重置视角",
                        tint = AccentBlue,
                        modifier = Modifier.size(16.dp),
                    )
                }
            }
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = AccentBlue.copy(alpha = 0.88f),
                modifier = Modifier.clickable { onOpenExportDialog() },
            ) {
                Text(
                    text = "🎞️ 存GIF",
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color.White,
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 5.dp),
                )
            }
        }

        if (!pageLoaded && webErr == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(modifier = Modifier.size(22.dp), strokeWidth = 2.dp, color = AccentBlue)
            }
        }
        if (webErr != null) {
            Box(Modifier.fillMaxSize().padding(10.dp), contentAlignment = Alignment.Center) {
                Text("预览异常：$webErr", color = AccentRose, fontSize = 11.sp)
            }
        }
    }
}
