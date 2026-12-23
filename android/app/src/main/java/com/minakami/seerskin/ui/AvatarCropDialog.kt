package com.minakami.seerskin.ui

import android.graphics.Bitmap
import android.graphics.Canvas as AndroidCanvas
import android.graphics.Paint as AndroidPaint
import android.graphics.Rect
import android.graphics.RectF
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.minakami.seerskin.core.AndroidSkinEngine
import kotlinx.coroutines.launch
import kotlin.math.max
import kotlin.math.min

/**
 * Pure pixel-exact crop geometry shared by the interactive Compose preview and the 200x200 Bitmap renderer.
 * Coordinates are normalized by boxSize so on-screen preview and final 200x200 output match pixel-for-pixel.
 */
object AvatarCropMath {

    /**
     * Compute destination rect [left, top, right, bottom] inside a square [0..boxSize] viewport.
     * - Base fit (`scale == 1f`) fits the entire image inside the square (`fitCenter`).
     * - `normPanX` / `normPanY` are translation offsets expressed as fractions of `boxSize`.
     */
    fun computeDestRect(
        srcW: Int,
        srcH: Int,
        boxSize: Float,
        scale: Float,
        normPanX: Float,
        normPanY: Float,
    ): FloatArray {
        val sw = max(1, srcW).toFloat()
        val sh = max(1, srcH).toFloat()
        val baseScale = min(boxSize / sw, boxSize / sh)
        val effScale = baseScale * scale.coerceIn(0.4f, 8.0f)
        val drawW = sw * effScale
        val drawH = sh * effScale
        val cx = boxSize * 0.5f + normPanX * boxSize
        val cy = boxSize * 0.5f + normPanY * boxSize
        return floatArrayOf(
            cx - drawW * 0.5f,
            cy - drawH * 0.5f,
            cx + drawW * 0.5f,
            cy + drawH * 0.5f,
        )
    }

    /**
     * Compute an intelligent upper-center face close-up framing (scale, normPanX, normPanY)
     * from the tight non-transparent bounding box of a full-body model render.
     */
    fun computeAutoFaceFraming(bmp: Bitmap): Triple<Float, Float, Float> {
        val w = bmp.width
        val h = bmp.height
        if (w <= 0 || h <= 0) return Triple(1.0f, 0f, 0f)
        val px = IntArray(w * h)
        bmp.getPixels(px, 0, w, 0, 0, w, h)
        var minX = w
        var minY = h
        var maxX = -1
        var maxY = -1
        for (y in 0 until h) {
            val row = y * w
            for (x in 0 until w) {
                if (((px[row + x] ushr 24) and 0xFF) > 12) {
                    if (x < minX) minX = x
                    if (x > maxX) maxX = x
                    if (y < minY) minY = y
                    if (y > maxY) maxY = y
                }
            }
        }
        if (maxX < minX || maxY < minY) return Triple(1.0f, 0f, 0f)
        val bw = (maxX - minX + 1).toFloat()
        val bh = (maxY - minY + 1).toFloat()
        val cx = (minX + maxX + 1) * 0.5f / w.toFloat()
        // Focus around upper-center (36% down the visible silhouette)
        val cy = (minY + bh * 0.36f) / h.toFloat()
        val cropFrac = (max(bw / w.toFloat(), bh / h.toFloat()) * 0.72f).coerceIn(0.28f, 0.95f)
        val scale = (1.0f / cropFrac).coerceIn(1.1f, 3.2f)
        val panX = (0.5f - cx) * scale
        val panY = (0.5f - cy) * scale
        return Triple(scale, panX.coerceIn(-1.5f, 1.5f), panY.coerceIn(-1.5f, 1.5f))
    }

    /**
     * Guarantee a software ARGB_8888 premultiplied Bitmap safe for Android RecordingCanvas & Compose Image.
     */
    fun ensureDrawablePremul(src: Bitmap): Bitmap {
        if (src.config == Bitmap.Config.ARGB_8888 && (!src.hasAlpha() || src.isPremultiplied)) {
            return src
        }
        val w = max(1, src.width)
        val h = max(1, src.height)
        val px = IntArray(w * h)
        src.getPixels(px, 0, w, 0, 0, w, h)
        val out = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        out.isPremultiplied = true
        out.setPixels(px, 0, w, 0, 0, w, h)
        return out
    }

    fun renderCroppedHead200(
        src: Bitmap,
        scale: Float,
        normPanX: Float,
        normPanY: Float,
        bgColorInt: Int, // 0 = transparent
    ): Bitmap {
        val safeSrc = ensureDrawablePremul(src)
        val out = Bitmap.createBitmap(200, 200, Bitmap.Config.ARGB_8888)
        val c = AndroidCanvas(out)
        if (bgColorInt != 0) {
            c.drawColor(bgColorInt)
        }
        val r = computeDestRect(safeSrc.width, safeSrc.height, 200f, scale, normPanX, normPanY)
        val paint = AndroidPaint(AndroidPaint.ANTI_ALIAS_FLAG or AndroidPaint.FILTER_BITMAP_FLAG)
        c.drawBitmap(safeSrc, Rect(0, 0, safeSrc.width, safeSrc.height), RectF(r[0], r[1], r[2], r[3]), paint)
        if (safeSrc !== src) safeSrc.recycle()
        return out
    }
}

private enum class AvatarSourceMode {
    OFFICIAL,
    MODEL,
    GALLERY,
}

/**
 * QQ-style interactive 200x200 avatar chooser & cropper dialog.
 * Lets users compare official head vs high-res model render (or pick from phone gallery),
 * then pinch-zoom & drag to frame the exact 200x200 portrait without ever forcing a guess.
 */
@Composable
fun AvatarCropDialog(
    title: String,
    targetPid: String,
    vm: StudioViewModel,
    skinPidHint: String = "",
    localBundlePath: String = "",
    initialGalleryUri: Uri? = null,
    confirmLabel: String = "✅ 确认使用此头像",
    onConfirm: (Bitmap) -> Unit,
    onDismiss: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var isLoading by remember { mutableStateOf(true) }
    var sources by remember { mutableStateOf<AndroidSkinEngine.AvatarSourceCandidates?>(null) }
    var galleryBmp by remember { mutableStateOf<Bitmap?>(null) }
    var activeMode by remember { mutableStateOf(AvatarSourceMode.OFFICIAL) }

    var scale by remember { mutableFloatStateOf(1.0f) }
    var normPanX by remember { mutableFloatStateOf(0.0f) }
    var normPanY by remember { mutableFloatStateOf(0.0f) }
    var bgMode by remember { mutableIntStateOf(0) } // 0 = transparent, 1 = deep blue (#0B1324), 2 = black

    val bgColorInt = when (bgMode) {
        1 -> 0xFF0B1324.toInt()
        2 -> 0xFF000000.toInt()
        else -> 0
    }

    // Recycle loaded bitmaps cleanly on close
    DisposableEffect(sources) {
        val snap = sources
        onDispose {
            snap?.officialHead?.let { if (!it.isRecycled) it.recycle() }
            snap?.modelFullBmp?.let { if (!it.isRecycled) it.recycle() }
            snap?.currentHead?.let { if (!it.isRecycled) it.recycle() }
        }
    }
    DisposableEffect(galleryBmp) {
        val g = galleryBmp
        onDispose {
            g?.let { if (!it.isRecycled) it.recycle() }
        }
    }

    val galleryPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) {
            scope.launch {
                val raw = vm.decodeGalleryBitmap(uri)
                val bmp = raw?.let { b ->
                    val s = AvatarCropMath.ensureDrawablePremul(b)
                    if (s !== b) b.recycle()
                    s
                }
                if (bmp != null) {
                    galleryBmp = bmp
                    activeMode = AvatarSourceMode.GALLERY
                    // Cover-fill initial framing for non-square photos
                    val aspect = max(bmp.width, bmp.height).toFloat() / max(1, min(bmp.width, bmp.height)).toFloat()
                    scale = aspect.coerceIn(1.0f, 2.2f)
                    normPanX = 0f
                    normPanY = 0f
                }
            }
        }
    }

    LaunchedEffect(targetPid, skinPidHint, localBundlePath, initialGalleryUri) {
        isLoading = true
        try {
            val loaded = vm.loadAvatarEditorSources(
                targetPid = targetPid,
                skinPidHint = skinPidHint,
                localBundlePath = localBundlePath,
            )
        val safeLoaded = AndroidSkinEngine.AvatarSourceCandidates(
                officialHead = loaded.officialHead?.let { b ->
                    val s = AvatarCropMath.ensureDrawablePremul(b)
                    if (s !== b) b.recycle()
                    s
                },
                officialLabel = loaded.officialLabel,
                modelFullBmp = loaded.modelFullBmp?.let { b ->
                    val s = AvatarCropMath.ensureDrawablePremul(b)
                    if (s !== b) b.recycle()
                    s
                },
                modelLabel = loaded.modelLabel,
                currentHead = loaded.currentHead?.let { b ->
                    val s = AvatarCropMath.ensureDrawablePremul(b)
                    if (s !== b) b.recycle()
                    s
                },
            )
            sources = safeLoaded
            if (initialGalleryUri != null) {
                val rawG = vm.decodeGalleryBitmap(initialGalleryUri)
                val gBmp = rawG?.let { b ->
                    val s = AvatarCropMath.ensureDrawablePremul(b)
                    if (s !== b) b.recycle()
                    s
                }
                if (gBmp != null) {
                    galleryBmp = gBmp
                    activeMode = AvatarSourceMode.GALLERY
                    val aspect = max(gBmp.width, gBmp.height).toFloat() / max(1, min(gBmp.width, gBmp.height)).toFloat()
                    scale = aspect.coerceIn(1.0f, 2.2f)
                    normPanX = 0f
                    normPanY = 0f
                }
            } else {
                // Default highlight whichever source is available (prefer official if present, else model with smart face framing)
                when {
                    safeLoaded.officialHead != null -> {
                        activeMode = AvatarSourceMode.OFFICIAL
                        scale = 1.0f
                        normPanX = 0f
                        normPanY = 0f
                    }
                    safeLoaded.modelFullBmp != null -> {
                        activeMode = AvatarSourceMode.MODEL
                        val (s, px, py) = AvatarCropMath.computeAutoFaceFraming(safeLoaded.modelFullBmp)
                        scale = s
                        normPanX = px
                        normPanY = py
                    }
                    else -> {
                        activeMode = AvatarSourceMode.GALLERY
                    }
                }
            }
        } finally {
            isLoading = false
        }
    }

    val activeBitmap: Bitmap? = when (activeMode) {
        AvatarSourceMode.OFFICIAL -> sources?.officialHead
        AvatarSourceMode.MODEL -> sources?.modelFullBmp
        AvatarSourceMode.GALLERY -> galleryBmp
    }?.takeIf { !it.isRecycled }

    val cropBoxDp = 248.dp
    val cropBoxPx = with(LocalDensity.current) { cropBoxDp.toPx() }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .widthIn(max = 520.dp)
                .fillMaxWidth(0.94f)
                .wrapContentHeight(),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, AccentTeal),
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
                        Text(title, fontWeight = FontWeight.ExtraBold, fontSize = 15.5.sp, color = TextPrimary)
                        Text(
                            "自由选择官方头像 / 模型缩略图 / 相册图，单指拖动、双指缩放精准构图",
                            fontSize = 11.sp,
                            color = TextSec,
                        )
                    }
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = TextSec)
                    }
                }

                if (isLoading) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(220.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            CircularProgressIndicator(color = AccentTeal)
                            Text("正在加载官方头像与 512px 实机模型预览...", fontSize = 12.sp, color = TextSec)
                        }
                    }
                } else {
                    // Two-option + Gallery visual preview selector
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        AvatarSourceCard(
                            label = "官方头像",
                            sub = if (sources?.officialHead != null) sources?.officialLabel.orEmpty() else "官方未制作",
                            bitmap = sources?.officialHead,
                            selected = activeMode == AvatarSourceMode.OFFICIAL,
                            enabled = sources?.officialHead != null,
                            modifier = Modifier.weight(1f),
                            onClick = {
                                activeMode = AvatarSourceMode.OFFICIAL
                                scale = 1.0f
                                normPanX = 0f
                                normPanY = 0f
                            },
                        )
                        AvatarSourceCard(
                            label = "模型缩略图",
                            sub = if (sources?.modelFullBmp != null) "可放大调大头" else "无可用模型",
                            bitmap = sources?.modelFullBmp,
                            selected = activeMode == AvatarSourceMode.MODEL,
                            enabled = sources?.modelFullBmp != null,
                            modifier = Modifier.weight(1f),
                            onClick = {
                                activeMode = AvatarSourceMode.MODEL
                                val m = sources?.modelFullBmp
                                if (m != null && !m.isRecycled) {
                                    val (s, px, py) = AvatarCropMath.computeAutoFaceFraming(m)
                                    scale = s
                                    normPanX = px
                                    normPanY = py
                                } else {
                                    scale = 1.0f
                                    normPanX = 0f
                                    normPanY = 0f
                                }
                            },
                        )
                        AvatarSourceCard(
                            label = "相册选图",
                            sub = if (galleryBmp != null) "点击重选" else "选任意图片",
                            bitmap = galleryBmp,
                            selected = activeMode == AvatarSourceMode.GALLERY && galleryBmp != null,
                            enabled = true,
                            isGalleryPlaceholder = galleryBmp == null,
                            modifier = Modifier.weight(1f),
                            onClick = {
                                galleryPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                            },
                        )
                    }

                    // QQ-style interactive crop box
                    Box(
                        modifier = Modifier.fillMaxWidth(),
                        contentAlignment = Alignment.Center,
                    ) {
                        Box(
                            modifier = Modifier
                                .size(cropBoxDp)
                                .clip(RoundedCornerShape(12.dp))
                                .clipToBounds()
                                .background(
                                    when (bgMode) {
                                        1 -> Color(0xFF0B1324)
                                        2 -> Color.Black
                                        else -> Color(0xFF151E30)
                                    }
                                )
                                .pointerInput(activeMode, activeBitmap) {
                                    detectTransformGestures { _, pan, zoom, _ ->
                                        val nextScale = (scale * zoom).coerceIn(0.5f, 6.0f)
                                        scale = nextScale
                                        if (cropBoxPx > 1f) {
                                            normPanX = (normPanX + pan.x / cropBoxPx).coerceIn(-3.0f, 3.0f)
                                            normPanY = (normPanY + pan.y / cropBoxPx).coerceIn(-3.0f, 3.0f)
                                        }
                                    }
                                },
                            contentAlignment = Alignment.Center,
                        ) {
                            if (activeBitmap != null) {
                                Canvas(modifier = Modifier.fillMaxSize()) {
                                    // Checkerboard hint when transparent background is selected
                                    if (bgMode == 0) {
                                        val tile = 16.dp.toPx()
                                        val cols = (size.width / tile).toInt() + 1
                                        val rows = (size.height / tile).toInt() + 1
                                        for (ry in 0 until rows) {
                                            for (rx in 0 until cols) {
                                                if ((rx + ry) % 2 == 0) {
                                                    drawRect(
                                                        color = Color(0xFF1D2940),
                                                        topLeft = Offset(rx * tile, ry * tile),
                                                        size = Size(tile, tile),
                                                    )
                                                }
                                            }
                                        }
                                    }

                                    // Draw active bitmap with exact same transform as 200x200 output
                                    val r = AvatarCropMath.computeDestRect(
                                        srcW = activeBitmap.width,
                                        srcH = activeBitmap.height,
                                        boxSize = size.width,
                                        scale = scale,
                                        normPanX = normPanX,
                                        normPanY = normPanY,
                                    )
                                    drawIntoCanvas { canvas ->
                                        val paint = AndroidPaint(AndroidPaint.ANTI_ALIAS_FLAG or AndroidPaint.FILTER_BITMAP_FLAG)
                                        canvas.nativeCanvas.drawBitmap(
                                            activeBitmap,
                                            Rect(0, 0, activeBitmap.width, activeBitmap.height),
                                            RectF(r[0], r[1], r[2], r[3]),
                                            paint,
                                        )
                                    }

                                    // QQ-style square frame + 4 corner brackets + subtle circle guide
                                    val sw = 2.dp.toPx()
                                    drawRect(
                                        color = AccentTeal.copy(alpha = 0.7f),
                                        style = Stroke(width = sw),
                                    )
                                    val cLen = 18.dp.toPx()
                                    val cStroke = 3.5.dp.toPx()
                                    val cornerCol = Color(0xFF5EEAD4)
                                    // Top-left
                                    drawLine(cornerCol, Offset(0f, cStroke / 2), Offset(cLen, cStroke / 2), cStroke)
                                    drawLine(cornerCol, Offset(cStroke / 2, 0f), Offset(cStroke / 2, cLen), cStroke)
                                    // Top-right
                                    drawLine(cornerCol, Offset(size.width - cLen, cStroke / 2), Offset(size.width, cStroke / 2), cStroke)
                                    drawLine(cornerCol, Offset(size.width - cStroke / 2, 0f), Offset(size.width - cStroke / 2, cLen), cStroke)
                                    // Bottom-left
                                    drawLine(cornerCol, Offset(0f, size.height - cStroke / 2), Offset(cLen, size.height - cStroke / 2), cStroke)
                                    drawLine(cornerCol, Offset(cStroke / 2, size.height - cLen), Offset(cStroke / 2, size.height), cStroke)
                                    // Bottom-right
                                    drawLine(cornerCol, Offset(size.width - cLen, size.height - cStroke / 2), Offset(size.width, size.height - cStroke / 2), cStroke)
                                    drawLine(cornerCol, Offset(size.width - cStroke / 2, size.height - cLen), Offset(size.width - cStroke / 2, size.height), cStroke)

                                    // Subtle dashed circle guide for round battle portraits
                                    drawCircle(
                                        color = Color.White.copy(alpha = 0.35f),
                                        radius = size.minDimension * 0.47f,
                                        style = Stroke(
                                            width = 1.dp.toPx(),
                                            pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 8f)),
                                        ),
                                    )
                                }
                            } else {
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(8.dp),
                                    modifier = Modifier.padding(16.dp),
                                ) {
                                    Text("暂无可用预览图", fontSize = 13.sp, color = TextSec)
                                    FilledTonalButton(
                                        onClick = {
                                            galleryPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                                        },
                                    ) { Text("📷 从手机相册选图", fontSize = 12.sp) }
                                }
                            }
                        }
                    }

                    // Zoom slider + quick framing buttons
                    if (activeBitmap != null) {
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text("缩放倍率：${"%.2f".format(scale)}x", fontSize = 11.5.sp, color = TextSec)
                                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                    if (activeMode == AvatarSourceMode.MODEL) {
                                        TextButton(
                                            onClick = {
                                                val (s, px, py) = AvatarCropMath.computeAutoFaceFraming(activeBitmap)
                                                scale = s
                                                normPanX = px
                                                normPanY = py
                                            },
                                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                                        ) { Text("✨ 自动特写", fontSize = 11.5.sp, color = AccentTeal) }
                                    }
                                    TextButton(
                                        onClick = { scale = 1.0f; normPanX = 0f; normPanY = 0f },
                                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                                    ) {
                                        Icon(Icons.Default.Refresh, null, modifier = Modifier.size(14.dp), tint = TextSec)
                                        Spacer(Modifier.width(2.dp))
                                        Text("居中复位", fontSize = 11.5.sp, color = TextSec)
                                    }
                                }
                            }
                            Slider(
                                value = scale.coerceIn(0.5f, 5.0f),
                                onValueChange = { scale = it },
                                valueRange = 0.5f..5.0f,
                                modifier = Modifier.fillMaxWidth(),
                            )
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text("背景底色：", fontSize = 11.5.sp, color = TextSec)
                                listOf(0 to "透明底", 1 to "深蓝底", 2 to "纯黑底").forEach { (idx, lbl) ->
                                    FilterChip(
                                        selected = bgMode == idx,
                                        onClick = { bgMode = idx },
                                        label = { Text(lbl, fontSize = 11.sp) },
                                    )
                                }
                            }
                        }
                    }

                    // Action buttons
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        OutlinedButton(onClick = onDismiss, modifier = Modifier.weight(0.85f)) {
                            Text("取消", fontSize = 12.5.sp)
                        }
                        Button(
                            onClick = {
                                val src = activeBitmap ?: return@Button
                                val out = AvatarCropMath.renderCroppedHead200(
                                    src = src,
                                    scale = scale,
                                    normPanX = normPanX,
                                    normPanY = normPanY,
                                    bgColorInt = bgColorInt,
                                )
                                onConfirm(out)
                            },
                            enabled = activeBitmap != null,
                            modifier = Modifier.weight(1.45f),
                        ) {
                            Text(confirmLabel, fontSize = 12.5.sp, fontWeight = FontWeight.Bold, maxLines = 1)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AvatarSourceCard(
    label: String,
    sub: String,
    bitmap: Bitmap?,
    selected: Boolean,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    isGalleryPlaceholder: Boolean = false,
    onClick: () -> Unit,
) {
    val borderCol = when {
        selected -> AccentTeal
        enabled -> BorderBlue
        else -> BorderBlue.copy(alpha = 0.35f)
    }
    Surface(
        color = if (selected) Color(0x2214B8A6) else BgElev,
        shape = RoundedCornerShape(10.dp),
        border = BorderStroke(if (selected) 1.5.dp else 1.dp, borderCol),
        modifier = modifier.clickable(enabled = enabled, onClick = onClick),
    ) {
        Column(
            modifier = Modifier.padding(6.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Box(
                modifier = Modifier
                    .size(54.dp)
                    .clip(RoundedCornerShape(8.dp))
                    .background(Color(0xFF0E1627))
                    .border(1.dp, BorderBlue.copy(alpha = 0.6f), RoundedCornerShape(8.dp)),
                contentAlignment = Alignment.Center,
            ) {
                if (bitmap != null && !bitmap.isRecycled) {
                    Image(
                        bitmap = bitmap.asImageBitmap(),
                        contentDescription = label,
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxSize(),
                    )
                } else if (isGalleryPlaceholder) {
                    Icon(Icons.Default.PhotoLibrary, null, tint = AccentTeal, modifier = Modifier.size(24.dp))
                } else {
                    Text("无", fontSize = 11.sp, color = TextSec)
                }
            }
            Text(
                label,
                fontSize = 11.5.sp,
                fontWeight = FontWeight.Bold,
                color = if (enabled) TextPrimary else TextSec,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                sub,
                fontSize = 9.5.sp,
                color = if (selected) AccentTeal else TextSec,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
