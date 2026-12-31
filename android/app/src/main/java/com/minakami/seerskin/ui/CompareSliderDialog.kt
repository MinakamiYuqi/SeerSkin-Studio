package com.minakami.seerskin.ui

import android.graphics.Bitmap
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.CompareArrows
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlin.math.roundToInt

private enum class CompareBackdropMode(val label: String) {
    CHECKER("网格底"),
    DARK("深色底"),
    LIGHT("浅色底"),
}

/**
 * 60FPS interactive horizontal split-slider comparison dialog for true 512px before/after
 * transparent sprite renders (original official backup vs. live swapped skin).
 */
@Composable
fun CompareSliderDialog(
    title: String,
    beforeBitmap: Bitmap?,
    afterBitmap: Bitmap?,
    beforeLabel: String = "原版官方",
    afterLabel: String = "换肤效果",
    loading: Boolean = false,
    onDismiss: () -> Unit,
) {
    var splitFraction by remember { mutableFloatStateOf(0.5f) }
    var backdropMode by remember { mutableStateOf(CompareBackdropMode.CHECKER) }
    var canvasSize by remember { mutableStateOf(IntSize.Zero) }

    val beforeImage = remember(beforeBitmap) {
        beforeBitmap?.takeIf { !it.isRecycled }?.asImageBitmap()
    }
    val afterImage = remember(afterBitmap) {
        afterBitmap?.takeIf { !it.isRecycled }?.asImageBitmap()
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier
                .fillMaxWidth(0.95f)
                .wrapContentHeight(),
            shape = RoundedCornerShape(18.dp),
            color = BgCard,
            border = BorderStroke(1.dp, BorderBlue),
        ) {
            Column(
                modifier = Modifier.padding(14.dp),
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
                            text = title,
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.5.sp,
                            color = TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = "左右拖动对比真原图细节 · 当前原版占比 ${(splitFraction * 100f).roundToInt()}%",
                            fontSize = 11.5.sp,
                            color = TextSec,
                        )
                    }
                    IconButton(onClick = onDismiss) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "关闭",
                            tint = TextSec,
                        )
                    }
                }

                // Backdrop switcher row
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "背景底色",
                        fontSize = 11.5.sp,
                        color = TextSec,
                    )
                    CompareBackdropMode.entries.forEach { mode ->
                        val selected = backdropMode == mode
                        Surface(
                            shape = RoundedCornerShape(999.dp),
                            color = if (selected) AccentBlue.copy(alpha = 0.22f) else BgElev,
                            border = BorderStroke(1.dp, if (selected) AccentBlue else BorderBlue),
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .clickable { backdropMode = mode },
                        ) {
                            Text(
                                text = mode.label,
                                fontSize = 11.5.sp,
                                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                color = if (selected) TextSkyHighlight else TextSec,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                            )
                        }
                    }
                }

                // Main 1:1 split comparison canvas
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .aspectRatio(1f)
                        .clip(RoundedCornerShape(14.dp))
                        .border(1.dp, BorderBlue, RoundedCornerShape(14.dp))
                        .clipToBounds()
                        .onSizeChanged { canvasSize = it }
                        .pointerInput(Unit) {
                            detectTapGestures { offset ->
                                if (size.width > 0) {
                                    splitFraction = (offset.x / size.width.toFloat()).coerceIn(0f, 1f)
                                }
                            }
                        }
                        .pointerInput(Unit) {
                            detectHorizontalDragGestures { change, _ ->
                                change.consume()
                                if (size.width > 0) {
                                    splitFraction = (change.position.x / size.width.toFloat()).coerceIn(0f, 1f)
                                }
                            }
                        },
                ) {
                    // 1) Backdrop layer
                    Canvas(modifier = Modifier.fillMaxSize()) {
                        when (backdropMode) {
                            CompareBackdropMode.CHECKER -> {
                                val cell = 16.dp.toPx()
                                val cols = (size.width / cell).toInt() + 1
                                val rows = (size.height / cell).toInt() + 1
                                val lightTile = Color(0xFF1E293B)
                                val darkTile = Color(0xFF111827)
                                for (r in 0 until rows) {
                                    for (c in 0 until cols) {
                                        drawRect(
                                            color = if ((r + c) % 2 == 0) lightTile else darkTile,
                                            topLeft = Offset(c * cell, r * cell),
                                            size = Size(cell, cell),
                                        )
                                    }
                                }
                            }
                            CompareBackdropMode.DARK -> {
                                drawRect(
                                    brush = Brush.verticalGradient(
                                        colors = listOf(Color(0xFF0A101E), Color(0xFF121C30)),
                                    ),
                                )
                            }
                            CompareBackdropMode.LIGHT -> {
                                drawRect(Color(0xFFF1F5F9))
                            }
                        }
                    }

                    // 2) After layer (right side / full base, 92% Fit)
                    if (afterImage != null) {
                        Box(
                            modifier = Modifier.fillMaxSize(),
                            contentAlignment = Alignment.Center,
                        ) {
                            Image(
                                bitmap = afterImage,
                                contentDescription = afterLabel,
                                contentScale = ContentScale.Fit,
                                modifier = Modifier.fillMaxSize(0.92f),
                            )
                        }
                    } else if (!loading) {
                        Box(
                            modifier = Modifier.fillMaxSize(),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = "暂无「$afterLabel」渲染图",
                                color = if (backdropMode == CompareBackdropMode.LIGHT) Color(0xFF475569) else TextSec,
                                fontSize = 12.sp,
                                textAlign = TextAlign.Center,
                            )
                        }
                    }

                    // 3) Before layer (left side clipped cleanly at splitFraction, exact same 92% Fit bounds!)
                    if (beforeImage != null) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .drawWithContent {
                                    val splitX = (size.width * splitFraction).coerceIn(0f, size.width)
                                    if (splitX > 0.5f) {
                                        clipRect(
                                            left = 0f,
                                            top = 0f,
                                            right = splitX,
                                            bottom = size.height,
                                        ) {
                                            this@drawWithContent.drawContent()
                                        }
                                    }
                                },
                            contentAlignment = Alignment.Center,
                        ) {
                            Image(
                                bitmap = beforeImage,
                                contentDescription = beforeLabel,
                                contentScale = ContentScale.Fit,
                                modifier = Modifier.fillMaxSize(0.92f),
                            )
                        }
                    } else if (!loading) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .drawWithContent {
                                    val splitX = (size.width * splitFraction).coerceIn(0f, size.width)
                                    if (splitX > 0.5f) {
                                        clipRect(0f, 0f, splitX, size.height) {
                                            this@drawWithContent.drawContent()
                                        }
                                    }
                                },
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = "暂无「$beforeLabel」原版渲染图",
                                color = if (backdropMode == CompareBackdropMode.LIGHT) Color(0xFF475569) else TextSec,
                                fontSize = 12.sp,
                                textAlign = TextAlign.Center,
                            )
                        }
                    }

                    // 4) Divider glow line + draggable thumb handle
                    if (canvasSize.width > 0) {
                        val density = LocalDensity.current
                        val handleRadiusPx = with(density) { 18.dp.toPx() }
                        val splitX = (canvasSize.width * splitFraction).coerceIn(0f, canvasSize.width.toFloat())

                        Canvas(modifier = Modifier.fillMaxSize()) {
                            val lineX = size.width * splitFraction
                            // Soft outer glow
                            drawLine(
                                color = AccentTeal.copy(alpha = 0.35f),
                                start = Offset(lineX, 0f),
                                end = Offset(lineX, size.height),
                                strokeWidth = 6.dp.toPx(),
                            )
                            // Crisp center line
                            drawLine(
                                brush = Brush.verticalGradient(
                                    colors = listOf(AccentBlue, Color.White, AccentTeal),
                                ),
                                start = Offset(lineX, 0f),
                                end = Offset(lineX, size.height),
                                strokeWidth = 2.dp.toPx(),
                            )
                        }

                        Box(
                            modifier = Modifier
                                .offset {
                                    IntOffset(
                                        x = (splitX - handleRadiusPx).roundToInt(),
                                        y = (canvasSize.height / 2f - handleRadiusPx).roundToInt(),
                                    )
                                }
                                .size(36.dp)
                                .clip(CircleShape)
                                .background(
                                    Brush.linearGradient(
                                        colors = listOf(AccentBlue, AccentTeal),
                                    ),
                                )
                                .border(2.dp, Color.White.copy(alpha = 0.92f), CircleShape),
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                imageVector = Icons.Default.CompareArrows,
                                contentDescription = "拖动滑块",
                                tint = Color.White,
                                modifier = Modifier.size(20.dp),
                            )
                        }
                    }

                    // 5) Corner floating labels
                    if (splitFraction > 0.14f) {
                        Surface(
                            modifier = Modifier
                                .align(Alignment.TopStart)
                                .padding(10.dp),
                            shape = RoundedCornerShape(999.dp),
                            color = Color(0xCC0B1220),
                            border = BorderStroke(1.dp, AccentBlue.copy(alpha = 0.65f)),
                        ) {
                            Text(
                                text = beforeLabel,
                                color = Color(0xFFE0F2FE),
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                            )
                        }
                    }

                    if (splitFraction < 0.86f) {
                        Surface(
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(10.dp),
                            shape = RoundedCornerShape(999.dp),
                            color = Color(0xCC0B1220),
                            border = BorderStroke(1.dp, AccentTeal.copy(alpha = 0.7f)),
                        ) {
                            Text(
                                text = afterLabel,
                                color = Color(0xFFCCFBF1),
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                            )
                        }
                    }

                    // 6) Loading overlay
                    if (loading) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .background(Color(0x9909101D)),
                            contentAlignment = Alignment.Center,
                        ) {
                            Column(
                                horizontalAlignment = Alignment.CenterHorizontally,
                                verticalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                CircularProgressIndicator(
                                    color = AccentTeal,
                                    strokeWidth = 3.dp,
                                    modifier = Modifier.size(34.dp),
                                )
                                Text(
                                    text = "正在渲染 512px 真原图对比帧...",
                                    color = Color.White,
                                    fontSize = 12.sp,
                                )
                            }
                        }
                    }
                }

                // Quick snap buttons
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    OutlinedButton(
                        onClick = { splitFraction = 1f },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 8.dp),
                        border = BorderStroke(1.dp, if (splitFraction >= 0.99f) AccentBlue else BorderBlue),
                        colors = ButtonDefaults.outlinedButtonColors(
                            containerColor = if (splitFraction >= 0.99f) AccentBlue.copy(alpha = 0.16f) else Color.Transparent,
                            contentColor = TextPrimary,
                        ),
                    ) {
                        Text("◀ 100% 原版", fontSize = 11.5.sp, maxLines = 1)
                    }
                    OutlinedButton(
                        onClick = { splitFraction = 0.5f },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 8.dp),
                        border = BorderStroke(1.dp, if (splitFraction in 0.45f..0.55f) AccentTeal else BorderBlue),
                        colors = ButtonDefaults.outlinedButtonColors(
                            containerColor = if (splitFraction in 0.45f..0.55f) AccentTeal.copy(alpha = 0.16f) else Color.Transparent,
                            contentColor = TextPrimary,
                        ),
                    ) {
                        Text("↔ 50% 对半", fontSize = 11.5.sp, maxLines = 1)
                    }
                    OutlinedButton(
                        onClick = { splitFraction = 0f },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 8.dp),
                        border = BorderStroke(1.dp, if (splitFraction <= 0.01f) AccentTeal else BorderBlue),
                        colors = ButtonDefaults.outlinedButtonColors(
                            containerColor = if (splitFraction <= 0.01f) AccentTeal.copy(alpha = 0.16f) else Color.Transparent,
                            contentColor = TextPrimary,
                        ),
                    ) {
                        Text("100% 换肤 ▶", fontSize = 11.5.sp, maxLines = 1)
                    }
                }
            }
        }
    }
}
