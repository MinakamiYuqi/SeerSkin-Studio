package com.minakami.seerskin.ui

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Bolt
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Collections
import androidx.compose.material.icons.filled.WarningAmber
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
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.minakami.seerskin.core.BatchImportEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Clean Compose dialog for bulk importing loose image packs by filename / Chinese name:
 * pick category -> multi-select images via system file picker -> review live match table ->
 * one-tap grouped bundle write.
 */
@Composable
fun BatchImportDialog(
    engine: BatchImportEngine,
    initialCategory: String = BatchImportEngine.CAT_PET_TYPE,
    onDismiss: () -> Unit,
    onApplied: (BatchImportEngine.BatchApplyResult) -> Unit = {},
) {
    val scope = rememberCoroutineScope()
    var selectedCategory by remember(initialCategory) { mutableStateOf(initialCategory) }
    var selectedUris by remember { mutableStateOf<List<Uri>>(emptyList()) }
    var matchItems by remember { mutableStateOf<List<BatchImportEngine.BatchMatchItem>>(emptyList()) }
    var disabledKeys by remember { mutableStateOf<Set<String>>(emptySet()) }
    var matchingLoading by remember { mutableStateOf(false) }
    var applying by remember { mutableStateOf(false) }
    var progressText by remember { mutableStateOf("") }
    var applyResult by remember { mutableStateOf<BatchImportEngine.BatchApplyResult?>(null) }
    var errorText by remember { mutableStateOf<String?>(null) }

    val currentSpec = remember(selectedCategory) {
        BatchImportEngine.CATEGORIES.firstOrNull { it.id == selectedCategory }
            ?: BatchImportEngine.CATEGORIES.first()
    }

    fun runPreview(cat: String, uris: List<Uri>) {
        if (uris.isEmpty()) {
            matchItems = emptyList()
            disabledKeys = emptySet()
            return
        }
        scope.launch {
            matchingLoading = true
            errorText = null
            applyResult = null
            try {
                val list = withContext(Dispatchers.IO) {
                    engine.previewMatches(cat, uris)
                }
                matchItems = list
                disabledKeys = emptySet()
            } catch (e: Throwable) {
                errorText = "匹配解析失败：${e.message ?: e.javaClass.simpleName}"
                matchItems = emptyList()
            } finally {
                matchingLoading = false
            }
        }
    }

    val multiPicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        if (uris.isNotEmpty()) {
            selectedUris = uris
            runPreview(selectedCategory, uris)
        }
    }

    val enabledMatches = remember(matchItems, disabledKeys) {
        matchItems.filter { it.matched && "${it.uri}::${it.targetSpriteName}" !in disabledKeys }
    }
    val matchedTotal = remember(matchItems) { matchItems.count { it.matched } }
    val unmatchedTotal = remember(matchItems) { matchItems.count { !it.matched } }
    val targetBundleCount = remember(enabledMatches) {
        enabledMatches.map { it.targetBundle }.distinct().size
    }

    Dialog(
        onDismissRequest = { if (!applying) onDismiss() },
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier
                .fillMaxWidth(0.95f)
                .fillMaxHeight(0.86f),
            shape = RoundedCornerShape(18.dp),
            color = BgCard,
            border = BorderStroke(1.dp, BorderBlue),
        ) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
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
                            text = "📦 按文件名批量导入散装图包",
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.5.sp,
                            color = TextPrimary,
                        )
                        Text(
                            text = "按目标资源包自动合批，单包仅编解码写入一次，百图也能秒完成",
                            fontSize = 11.5.sp,
                            color = TextSec,
                        )
                    }
                    IconButton(onClick = { if (!applying) onDismiss() }, enabled = !applying) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = TextSec)
                    }
                }

                // Category tabs
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    BatchImportEngine.CATEGORIES.forEach { spec ->
                        val active = spec.id == selectedCategory
                        Surface(
                            shape = RoundedCornerShape(999.dp),
                            color = if (active) AccentBlue.copy(alpha = 0.22f) else BgElev,
                            border = BorderStroke(1.dp, if (active) AccentBlue else BorderBlue),
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .clickable(enabled = !applying) {
                                    if (selectedCategory != spec.id) {
                                        selectedCategory = spec.id
                                        if (selectedUris.isNotEmpty()) {
                                            runPreview(spec.id, selectedUris)
                                        }
                                    }
                                },
                        ) {
                            Text(
                                text = spec.label,
                                fontSize = 12.sp,
                                fontWeight = if (active) FontWeight.Bold else FontWeight.Normal,
                                color = if (active) TextSkyHighlight else TextSec,
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                            )
                        }
                    }
                }

                // Category naming hint + Multi-pick button
                Surface(
                    shape = RoundedCornerShape(12.dp),
                    color = BgElev,
                    border = BorderStroke(1.dp, BorderBlue),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(
                        modifier = Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = currentSpec.hint,
                            fontSize = 12.sp,
                            color = TextPrimary,
                        )
                        Text(
                            text = currentSpec.exampleNames,
                            fontSize = 11.sp,
                            color = TextSkyHighlight,
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Button(
                                onClick = { multiPicker.launch(arrayOf("image/*")) },
                                enabled = !applying && !matchingLoading,
                                colors = ButtonDefaults.buttonColors(containerColor = AccentBlue),
                                shape = RoundedCornerShape(10.dp),
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                            ) {
                                Icon(Icons.Default.Collections, contentDescription = null, modifier = Modifier.size(16.dp))
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    text = if (selectedUris.isEmpty()) "多选图片文件" else "重新多选（已选 ${selectedUris.size} 张）",
                                    fontSize = 12.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                )
                            }
                            if (matchItems.isNotEmpty() && !applying) {
                                Text(
                                    text = "已匹配 $matchedTotal · 未匹配 $unmatchedTotal",
                                    fontSize = 11.5.sp,
                                    color = if (matchedTotal > 0) AccentEmerald else AccentAmber,
                                    fontWeight = FontWeight.SemiBold,
                                )
                            }
                        }
                    }
                }

                // Error banner
                errorText?.let { err ->
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = AccentDanger.copy(alpha = 0.14f),
                        border = BorderStroke(1.dp, AccentDanger.copy(alpha = 0.5f)),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            text = err,
                            color = AccentRose,
                            fontSize = 12.sp,
                            modifier = Modifier.padding(10.dp),
                        )
                    }
                }

                // Result banner
                applyResult?.let { res ->
                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = AccentEmerald.copy(alpha = 0.14f),
                        border = BorderStroke(1.dp, AccentEmerald.copy(alpha = 0.55f)),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(
                            modifier = Modifier.padding(10.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Text(
                                text = res.summary,
                                color = AccentEmerald,
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                            if (res.failedItems.isNotEmpty()) {
                                Text(
                                    text = "失败详情：${res.failedItems.take(3).joinToString("；")}",
                                    color = TextWarnBanner,
                                    fontSize = 11.sp,
                                )
                            }
                        }
                    }
                }

                // Progress indicator during matching or writing
                if (matchingLoading || applying) {
                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        LinearProgressIndicator(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(4.dp)
                                .clip(RoundedCornerShape(999.dp)),
                            color = AccentTeal,
                            trackColor = BgElev,
                        )
                        Text(
                            text = if (matchingLoading) "正在扫描清单并匹配文件名..." else progressText.ifEmpty { "正在批量回写资源包..." },
                            fontSize = 11.5.sp,
                            color = TextSkyHighlight,
                        )
                    }
                }

                // Match preview list
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                ) {
                    if (matchItems.isEmpty() && !matchingLoading) {
                        Surface(
                            modifier = Modifier.fillMaxSize(),
                            shape = RoundedCornerShape(12.dp),
                            color = BgElev.copy(alpha = 0.6f),
                            border = BorderStroke(1.dp, BorderBlue.copy(alpha = 0.5f)),
                        ) {
                            Box(
                                modifier = Modifier.fillMaxSize(),
                                contentAlignment = Alignment.Center,
                            ) {
                                Text(
                                    text = "点击上方「多选图片文件」一次选中多张图\n软件会自动按文件名 / 中文名匹配并预览结果",
                                    color = TextSec,
                                    fontSize = 12.5.sp,
                                    lineHeight = 20.sp,
                                )
                            }
                        }
                    } else {
                        LazyColumn(
                            modifier = Modifier.fillMaxSize(),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            itemsIndexed(
                                items = matchItems,
                                key = { idx, item -> "${idx}_${item.uri}_${item.targetSpriteName}" },
                            ) { _, item ->
                                val itemKey = "${item.uri}::${item.targetSpriteName}"
                                val checked = item.matched && itemKey !in disabledKeys
                                Surface(
                                    shape = RoundedCornerShape(10.dp),
                                    color = if (item.matched) BgElev else BgWarnBanner.copy(alpha = 0.35f),
                                    border = BorderStroke(
                                        1.dp,
                                        if (item.matched) {
                                            if (checked) AccentTeal.copy(alpha = 0.55f) else BorderBlue
                                        } else {
                                            AccentAmber.copy(alpha = 0.4f)
                                        },
                                    ),
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clip(RoundedCornerShape(10.dp))
                                        .clickable(enabled = item.matched && !applying) {
                                            disabledKeys = if (itemKey in disabledKeys) {
                                                disabledKeys - itemKey
                                            } else {
                                                disabledKeys + itemKey
                                            }
                                        },
                                ) {
                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .padding(horizontal = 10.dp, vertical = 8.dp),
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        if (item.matched) {
                                            Checkbox(
                                                checked = checked,
                                                onCheckedChange = { isChecked ->
                                                    disabledKeys = if (isChecked) disabledKeys - itemKey else disabledKeys + itemKey
                                                },
                                                enabled = !applying,
                                                modifier = Modifier.size(22.dp),
                                            )
                                        } else {
                                            Icon(
                                                imageVector = Icons.Default.WarningAmber,
                                                contentDescription = null,
                                                tint = AccentAmber,
                                                modifier = Modifier.size(20.dp),
                                            )
                                        }

                                        Column(modifier = Modifier.weight(1f)) {
                                            Text(
                                                text = item.fileName,
                                                fontSize = 12.5.sp,
                                                fontWeight = FontWeight.SemiBold,
                                                color = TextPrimary,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis,
                                            )
                                            if (item.matched) {
                                                Text(
                                                    text = "→ ${item.targetDisplayName} · ${item.matchReason}",
                                                    fontSize = 11.sp,
                                                    color = AccentTeal,
                                                    maxLines = 1,
                                                    overflow = TextOverflow.Ellipsis,
                                                )
                                            } else {
                                                Text(
                                                    text = item.matchReason,
                                                    fontSize = 11.sp,
                                                    color = TextWarnBanner,
                                                    maxLines = 1,
                                                    overflow = TextOverflow.Ellipsis,
                                                )
                                            }
                                        }

                                        if (item.matched && checked) {
                                            Icon(
                                                imageVector = Icons.Default.CheckCircle,
                                                contentDescription = null,
                                                tint = AccentEmerald,
                                                modifier = Modifier.size(16.dp),
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // Bottom action bar
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    OutlinedButton(
                        onClick = onDismiss,
                        enabled = !applying,
                        border = BorderStroke(1.dp, BorderBlue),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Text("关闭", color = TextSec, fontSize = 12.5.sp)
                    }
                    Button(
                        onClick = {
                            if (enabledMatches.isEmpty() || applying) return@Button
                            scope.launch {
                                applying = true
                                errorText = null
                                progressText = "准备合批写入 ${enabledMatches.size} 张图片..."
                                try {
                                    val res = withContext(Dispatchers.IO) {
                                        engine.applyBatch(
                                            category = selectedCategory,
                                            matches = enabledMatches,
                                            onProgress = { msg -> progressText = msg },
                                        )
                                    }
                                    applyResult = res
                                    onApplied(res)
                                } catch (e: Throwable) {
                                    errorText = "批量写入失败：${e.message ?: e.javaClass.simpleName}"
                                } finally {
                                    applying = false
                                }
                            }
                        },
                        enabled = enabledMatches.isNotEmpty() && !applying && !matchingLoading,
                        modifier = Modifier.weight(1f),
                        colors = ButtonDefaults.buttonColors(containerColor = AccentTeal),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Icon(Icons.Default.Bolt, contentDescription = null, modifier = Modifier.size(17.dp))
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = if (enabledMatches.isEmpty()) {
                                "请先选择可匹配的图片"
                            } else {
                                "一键极速批量写入（${enabledMatches.size} 张 / $targetBundleCount 包）"
                            },
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }
    }
}
