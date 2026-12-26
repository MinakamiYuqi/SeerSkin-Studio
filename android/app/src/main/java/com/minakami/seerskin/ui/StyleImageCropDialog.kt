package com.minakami.seerskin.ui

import android.graphics.Bitmap
import android.graphics.Canvas as AndroidCanvas
import android.graphics.Paint as AndroidPaint
import android.graphics.Rect
import android.graphics.RectF
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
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
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlin.math.max
import kotlin.math.min

/**
 * Universal touch pinch-zoom & drag crop dialog for any target aspect ratio
 * (16:9 battle wallpaper, 1724:798 lobby BG, 1488:808 namecard, 1:1 avatar/frame/emoji).
 */
@Composable
fun StyleImageCropDialog(
    title: String,
    sourceBitmap: Bitmap,
    targetWidth: Int,
    targetHeight: Int,
    onDismiss: () -> Unit,
    onConfirm: (Bitmap) -> Unit,
) {
    val safeBmp = remember(sourceBitmap) { AvatarCropMath.ensureDrawablePremul(sourceBitmap) }
    val aspect = (targetWidth.toFloat() / max(1, targetHeight).toFloat()).coerceIn(0.4f, 2.6f)

    // Default scale fills the target frame cleanly (cover)
    val coverScale = remember(safeBmp, aspect) {
        val imgAspect = safeBmp.width.toFloat() / max(1, safeBmp.height).toFloat()
        if (imgAspect > aspect) imgAspect / aspect else aspect / imgAspect
    }
    var scale by remember(safeBmp, aspect) { mutableFloatStateOf(coverScale.coerceIn(1.0f, 3.0f)) }
    var panX by remember(safeBmp, aspect) { mutableFloatStateOf(0f) }
    var panY by remember(safeBmp, aspect) { mutableFloatStateOf(0f) }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier
                .fillMaxWidth(0.94f)
                .wrapContentHeight(),
            shape = RoundedCornerShape(18.dp),
            color = BgCard,
            border = BorderStroke(1.dp, BorderBlue),
        ) {
            Column(
                modifier = Modifier.padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            text = title,
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.sp,
                            color = TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = "双指缩放 / 单指拖动构图 · 目标 ${targetWidth}×${targetHeight}",
                            fontSize = 11.5.sp,
                            color = TextSec,
                        )
                    }
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = TextSec)
                    }
                }

                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 180.dp, max = 320.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .aspectRatio(aspect, matchHeightConstraintsFirst = aspect < 1.15f)
                            .clip(RoundedCornerShape(10.dp))
                            .background(Color(0xFF0B1120))
                            .border(1.5.dp, AccentTeal, RoundedCornerShape(10.dp))
                            .clipToBounds()
                            .pointerInput(Unit) {
                                detectTransformGestures { _, pan, zoom, _ ->
                                    val w = max(1f, size.width.toFloat())
                                    val h = max(1f, size.height.toFloat())
                                    scale = (scale * zoom).coerceIn(0.45f, 8.0f)
                                    panX = (panX + pan.x / w).coerceIn(-2.5f, 2.5f)
                                    panY = (panY + pan.y / h).coerceIn(-2.5f, 2.5f)
                                }
                            },
                    ) {
                        Canvas(modifier = Modifier.fillMaxSize()) {
                            val vw = size.width
                            val vh = size.height
                            val baseScale = min(vw / safeBmp.width.toFloat(), vh / safeBmp.height.toFloat())
                            val eff = baseScale * scale
                            val dw = safeBmp.width * eff
                            val dh = safeBmp.height * eff
                            val cx = vw * 0.5f + panX * vw
                            val cy = vh * 0.5f + panY * vh
                            val dst = RectF(cx - dw * 0.5f, cy - dh * 0.5f, cx + dw * 0.5f, cy + dh * 0.5f)
                            drawIntoCanvas { canvas ->
                                val paint = AndroidPaint(AndroidPaint.ANTI_ALIAS_FLAG or AndroidPaint.FILTER_BITMAP_FLAG)
                                canvas.nativeCanvas.drawBitmap(
                                    safeBmp,
                                    Rect(0, 0, safeBmp.width, safeBmp.height),
                                    dst,
                                    paint,
                                )
                            }
                            // Subtle rule-of-thirds guides
                            val guideColor = Color.White.copy(alpha = 0.22f)
                            drawLine(guideColor, Offset(vw / 3f, 0f), Offset(vw / 3f, vh), strokeWidth = 1f)
                            drawLine(guideColor, Offset(vw * 2f / 3f, 0f), Offset(vw * 2f / 3f, vh), strokeWidth = 1f)
                            drawLine(guideColor, Offset(0f, vh / 3f), Offset(vw, vh / 3f), strokeWidth = 1f)
                            drawLine(guideColor, Offset(0f, vh * 2f / 3f), Offset(vw, vh * 2f / 3f), strokeWidth = 1f)
                        }
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(
                        onClick = {
                            scale = coverScale.coerceIn(1.0f, 3.0f)
                            panX = 0f
                            panY = 0f
                        },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    ) {
                        Text("铺满框", fontSize = 12.sp)
                    }
                    OutlinedButton(
                        onClick = {
                            scale = 1.0f
                            panX = 0f
                            panY = 0f
                        },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
                    ) {
                        Icon(Icons.Default.Refresh, null, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("完整留边", fontSize = 12.sp)
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    OutlinedButton(
                        onClick = onDismiss,
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("取消")
                    }
                    Button(
                        onClick = {
                            val out = renderCroppedBitmap(
                                src = safeBmp,
                                outW = targetWidth,
                                outH = targetHeight,
                                scale = scale,
                                normPanX = panX,
                                normPanY = panY,
                            )
                            onConfirm(out)
                        },
                        modifier = Modifier.weight(1.4f),
                    ) {
                        Text("✅ 确认裁剪并写入")
                    }
                }
            }
        }
    }
}

private fun renderCroppedBitmap(
    src: Bitmap,
    outW: Int,
    outH: Int,
    scale: Float,
    normPanX: Float,
    normPanY: Float,
): Bitmap {
    val w = max(1, outW)
    val h = max(1, outH)
    val out = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
    val canvas = AndroidCanvas(out)
    val baseScale = min(w.toFloat() / src.width.toFloat(), h.toFloat() / src.height.toFloat())
    val eff = baseScale * scale
    val dw = src.width * eff
    val dh = src.height * eff
    val cx = w * 0.5f + normPanX * w
    val cy = h * 0.5f + normPanY * h
    val paint = AndroidPaint(AndroidPaint.ANTI_ALIAS_FLAG or AndroidPaint.FILTER_BITMAP_FLAG)
    canvas.drawBitmap(
        src,
        Rect(0, 0, src.width, src.height),
        RectF(cx - dw * 0.5f, cy - dh * 0.5f, cx + dw * 0.5f, cy + dh * 0.5f),
        paint,
    )
    return out
}
