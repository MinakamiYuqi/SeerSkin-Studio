package com.minakami.seerskin.ui

import android.graphics.Bitmap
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
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.minakami.seerskin.core.AndroidSkinEngine

/**
 * Beginner-friendly searchable single/multi-select Pet Picker field & modal sheet.
 * Replaces raw numeric-ID text inputs across the Android app (parity with PC v1.5.2 PetPicker).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun PetPickerField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    placeholder: String,
    vm: StudioViewModel,
    modifier: Modifier = Modifier,
    multiSelect: Boolean = false,
    pickerTitle: String = if (multiSelect) "搜索并多选精灵" else "搜索选择精灵",
    defaultFilter: String = "all",
    supportingHint: String = "",
) {
    var showPicker by remember { mutableStateOf(false) }

    val parsedIds = remember(value) {
        value.trim()
            .split(Regex("[\\s,，;；/]+"))
            .map { it.removePrefix("#").trim() }
            .filter { it.isNotEmpty() && it.all(Char::isDigit) }
            .distinct()
    }
    val catalogById = remember(vm.catalog) { vm.catalog.associateBy { it.id } }

    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(5.dp)) {
        OutlinedTextField(
            value = value,
            onValueChange = onValueChange,
            label = { Text(label, maxLines = 1, overflow = TextOverflow.Ellipsis) },
            placeholder = { Text(placeholder, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis) },
            singleLine = true,
            keyboardOptions = KeyboardOptions(
                keyboardType = if (multiSelect) KeyboardType.Text else KeyboardType.Number,
            ),
            trailingIcon = {
                TextButton(
                    onClick = { showPicker = true },
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                ) {
                    Icon(Icons.Default.Search, null, modifier = Modifier.size(16.dp), tint = AccentTeal)
                    Spacer(Modifier.width(2.dp))
                    Text(
                        if (multiSelect) "选多只" else "选精灵",
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.Bold,
                        color = AccentTeal,
                    )
                }
            },
            modifier = Modifier.fillMaxWidth(),
        )

        if (parsedIds.isNotEmpty()) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(5.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                parsedIds.take(12).forEach { pid ->
                    val name = catalogById[pid]?.name ?: vm.engine.getPetName(pid)
                    Surface(
                        color = Color(0x263B82F6),
                        shape = RoundedCornerShape(8.dp),
                        border = BorderStroke(1.dp, AccentBlue.copy(alpha = 0.55f)),
                    ) {
                        Row(
                            modifier = Modifier
                                .clickable {
                                    val next = parsedIds.filterNot { it == pid }.joinToString(", ")
                                    onValueChange(next)
                                }
                                .padding(horizontal = 7.dp, vertical = 3.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Text(
                                text = "$name #$pid",
                                fontSize = 11.sp,
                                color = Color(0xFFDBEAFE),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Icon(
                                Icons.Default.Close,
                                contentDescription = "移除",
                                tint = Color(0xFF93C5FD),
                                modifier = Modifier.size(13.dp),
                            )
                        }
                    }
                }
                if (parsedIds.size > 12) {
                    Surface(color = Color(0x2214B8A6), shape = RoundedCornerShape(8.dp)) {
                        Text(
                            "+${parsedIds.size - 12} 只",
                            fontSize = 11.sp,
                            color = AccentTeal,
                            modifier = Modifier.padding(horizontal = 7.dp, vertical = 3.dp),
                        )
                    }
                }
            }
        } else if (supportingHint.isNotEmpty()) {
            Text(
                text = supportingHint,
                fontSize = 11.sp,
                color = TextSec,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }

    if (showPicker) {
        PetPickerDialog(
            title = pickerTitle,
            vm = vm,
            multiSelect = multiSelect,
            initialSelected = parsedIds,
            defaultFilter = defaultFilter,
            onConfirm = { chosen ->
                onValueChange(chosen.joinToString(", "))
                showPicker = false
            },
            onDismiss = { showPicker = false },
        )
    }
}

@Composable
fun PetPickerDialog(
    title: String,
    vm: StudioViewModel,
    multiSelect: Boolean,
    initialSelected: List<String>,
    defaultFilter: String = "all",
    onConfirm: (List<String>) -> Unit,
    onDismiss: () -> Unit,
) {
    var query by remember { mutableStateOf("") }
    var filter by remember { mutableStateOf(defaultFilter) }
    var limit by remember { mutableIntStateOf(80) }
    val selected = remember { mutableStateListOf<String>().apply { addAll(initialSelected) } }
    val catalogById = remember(vm.catalog) { vm.catalog.associateBy { it.id } }

    val (filteredAll, _) = remember(vm.catalog, query, filter) {
        AndroidSkinEngine.filterAndSortCatalog(
            items = vm.catalog,
            query = query,
            filterMode = filter,
            specialSubFilter = "all",
            descOrder = true,
        )
    }
    val visible = remember(filteredAll, limit) { filteredAll.take(limit) }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Card(
            modifier = Modifier
                .fillMaxWidth(0.95f)
                .fillMaxHeight(0.86f),
            shape = RoundedCornerShape(18.dp),
            colors = CardDefaults.cardColors(containerColor = BgCard),
            border = BorderStroke(1.dp, BorderBlue),
        ) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(title, fontWeight = FontWeight.ExtraBold, fontSize = 15.5.sp, color = TextPrimary)
                        Text(
                            if (multiSelect) "可勾选多只精灵批量处理 · 支持搜中文名/序号/备注"
                            else "点击任意精灵即可选中 · 支持搜中文名/序号/备注",
                            fontSize = 11.sp,
                            color = TextSec,
                        )
                    }
                    IconButton(onClick = onDismiss) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = TextSec)
                    }
                }

                OutlinedTextField(
                    value = query,
                    onValueChange = {
                        query = it
                        limit = 80
                    },
                    placeholder = { Text("搜精灵名、序号或备注（如 雷伊 / 混元天尊 / 5357）", fontSize = 12.sp) },
                    leadingIcon = { Icon(Icons.Default.Search, null, modifier = Modifier.size(18.dp)) },
                    trailingIcon = if (query.isNotEmpty()) {
                        {
                            IconButton(onClick = { query = "" }) {
                                Icon(Icons.Default.Close, null, modifier = Modifier.size(16.dp))
                            }
                        }
                    } else null,
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )

                LazyRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    val quickFilters = listOf(
                        "all" to "全部",
                        "cached" to "已缓存",
                        "special" to "🌟 特殊建模",
                        "skin" to "精灵皮肤",
                        "transform" to "含变形",
                        "spine" to "✨ Spine",
                    )
                    items(quickFilters, key = { it.first }) { (key, lbl) ->
                        FilterChip(
                            selected = filter == key,
                            onClick = {
                                filter = key
                                limit = 80
                            },
                            label = { Text(lbl, fontSize = 11.5.sp, maxLines = 1) },
                        )
                    }
                }

                if (multiSelect && selected.isNotEmpty()) {
                    LazyRow(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        item {
                            Text(
                                "已选(${selected.size}):",
                                fontSize = 11.5.sp,
                                fontWeight = FontWeight.Bold,
                                color = AccentTeal,
                            )
                        }
                        items(selected.toList(), key = { "sel_$it" }) { pid ->
                            val nm = catalogById[pid]?.name ?: "#$pid"
                            InputChip(
                                selected = true,
                                onClick = { selected.remove(pid) },
                                label = { Text("$nm #$pid", fontSize = 11.sp, maxLines = 1) },
                                trailingIcon = { Icon(Icons.Default.Close, null, modifier = Modifier.size(13.dp)) },
                            )
                        }
                    }
                }

                Text(
                    text = "匹配 ${filteredAll.size} 只（显示前 ${visible.size} 只）",
                    fontSize = 11.sp,
                    color = TextSec,
                )

                LazyColumn(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    if (visible.isEmpty()) {
                        item {
                            Text(
                                text = if (vm.catalog.isEmpty()) "请先前往「管理 → 权限设置」完成授权以加载本地图鉴。"
                                else "没有找到匹配的精灵，试试清空筛选或输入数字序号。",
                                fontSize = 12.5.sp,
                                color = TextSec,
                                modifier = Modifier.padding(16.dp),
                            )
                        }
                    } else {
                        items(visible, key = { it.id }) { pet ->
                            val isSel = pet.id in selected
                            PickerPetRow(
                                pet = pet,
                                vm = vm,
                                multiSelect = multiSelect,
                                isSelected = isSel,
                                onClick = {
                                    if (multiSelect) {
                                        if (isSel) selected.remove(pet.id) else selected.add(pet.id)
                                    } else {
                                        onConfirm(listOf(pet.id))
                                    }
                                },
                            )
                        }
                        if (visible.size < filteredAll.size) {
                            item {
                                OutlinedButton(
                                    onClick = { limit += 100 },
                                    modifier = Modifier.fillMaxWidth(),
                                ) { Text("加载更多（还有 ${filteredAll.size - visible.size} 只）", fontSize = 12.sp) }
                            }
                        }
                    }
                }

                if (multiSelect) {
                    HorizontalDivider(color = BorderBlue)
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedButton(
                            onClick = { selected.clear() },
                            enabled = selected.isNotEmpty(),
                        ) { Text("清空", fontSize = 12.sp) }
                        Button(
                            onClick = { onConfirm(selected.toList()) },
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(
                                if (selected.isEmpty()) "确认（未选）" else "确认选择（共 ${selected.size} 只）",
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PickerPetRow(
    pet: AndroidSkinEngine.PetCatalogItem,
    vm: StudioViewModel,
    multiSelect: Boolean,
    isSelected: Boolean,
    onClick: () -> Unit,
) {
    val bmp by produceState<Bitmap?>(
        initialValue = null,
        key1 = pet.id,
        key2 = pet.avatarKind,
        key3 = pet.avatarPid,
    ) {
        value = vm.loadAvatarBitmap(pet)
    }

    val shape = RoundedCornerShape(10.dp)
    Surface(
        color = if (isSelected) Color(0x283B82F6) else BgElev,
        shape = shape,
        border = BorderStroke(1.dp, if (isSelected) AccentBlue else BorderBlue.copy(alpha = 0.6f)),
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (multiSelect) {
                Checkbox(
                    checked = isSelected,
                    onCheckedChange = { onClick() },
                    modifier = Modifier.size(22.dp),
                )
            }
            Box(
                modifier = Modifier
                    .size(40.dp)
                    .clip(RoundedCornerShape(8.dp))
                    .background(Color(0xFF121A2B))
                    .border(1.dp, BorderBlue, RoundedCornerShape(8.dp)),
                contentAlignment = Alignment.Center,
            ) {
                if (bmp != null) {
                    Image(
                        bitmap = bmp!!.asImageBitmap(),
                        contentDescription = pet.name,
                        contentScale = if (pet.avatarKind == "model_thumb") ContentScale.Fit else ContentScale.Crop,
                        modifier = Modifier.fillMaxSize(),
                    )
                } else {
                    Text("#${pet.id}", fontSize = 9.sp, color = TextSec, maxLines = 1)
                }
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        pet.name,
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.5.sp,
                        color = TextPrimary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    Spacer(Modifier.width(5.dp))
                    Text(
                        "#${pet.id}",
                        fontSize = 11.sp,
                        color = TextSec,
                        fontFamily = FontFamily.Monospace,
                    )
                }
                val subText = buildString {
                    when {
                        pet.isEmptyShell -> append("无演出空壳")
                        pet.remasterRecommended -> append("早期矢量·建议高清重制")
                        pet.cached -> append("已缓存")
                        pet.modelKind == "real_id" -> append("复用 #${pet.realId}")
                        else -> append("未缓存(可自动拉取)")
                    }
                    if (pet.transform > 0) append(" · 含变形 #${pet.transform}")
                    if (pet.specialNote.isNotEmpty()) append(" · ${pet.specialNote}")
                }
                Text(
                    subText,
                    fontSize = 11.sp,
                    color = if (pet.remasterRecommended) AccentAmber else TextSec,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}
