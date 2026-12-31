package com.minakami.seerskin.core

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.filled.SwapHoriz
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import com.minakami.seerskin.ui.AccentAmber
import com.minakami.seerskin.ui.AccentBlue
import com.minakami.seerskin.ui.AccentDanger
import com.minakami.seerskin.ui.AccentEmerald
import com.minakami.seerskin.ui.AccentTeal
import com.minakami.seerskin.ui.BgAccentPill
import com.minakami.seerskin.ui.BgCard
import com.minakami.seerskin.ui.BgElev
import com.minakami.seerskin.ui.BorderBlue
import com.minakami.seerskin.ui.TextAccentPill
import com.minakami.seerskin.ui.TextPrimary
import com.minakami.seerskin.ui.TextSec
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/**
 * Local multi-profile "Full Outfit Preset" manager (本地多套整装方案一键秒切).
 *
 * Stores each saved profile as a standard cross-platform `.seerskin` package under
 * `filesDir/profiles/<id>.seerskin` backed by [ThemePackEngine], plus a permanent built-in
 * clean-official slot (`__clean_official__`) for one-tap rollback.
 */
class ProfileManager(
    private val context: Context,
    private val themePackEngine: ThemePackEngine,
    private val skinEngine: AndroidSkinEngine,
    private val modesEngine: ModesEngine,
) {
    companion object {
        const val CLEAN_OFFICIAL_ID = "__clean_official__"
        const val CLEAN_OFFICIAL_NAME = "🧼 纯净官版（一键清空）"

        /**
         * Share a profile `.seerskin` package via system chooser (QQ / WeChat / Files).
         * Safely mirrors the file into FileProvider-authorized `filesDir/theme_packs/` if needed.
         */
        fun shareProfileFile(context: Context, file: File, displayName: String = file.name): Boolean {
            if (!file.isFile) return false
            val authority = "${context.packageName}.fileprovider"
            val uri = try {
                FileProvider.getUriForFile(context, authority, file)
            } catch (_: Throwable) {
                val safeStem = displayName.replace(Regex("[^A-Za-z0-9\\u4e00-\\u9fa5_.-]"), "_")
                    .removeSuffix(".seerskin")
                    .ifEmpty { file.nameWithoutExtension }
                val mirrorDir = File(context.filesDir, "theme_packs").apply { mkdirs() }
                val mirror = File(mirrorDir, "$safeStem.seerskin")
                file.copyTo(mirror, overwrite = true)
                FileProvider.getUriForFile(context, authority, mirror)
            }
            val sendIntent = Intent(Intent.ACTION_SEND).apply {
                type = "application/octet-stream"
                putExtra(Intent.EXTRA_STREAM, uri)
                putExtra(Intent.EXTRA_SUBJECT, "SeerSkin 整装方案：$displayName")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            val chooser = Intent.createChooser(sendIntent, "分享整装方案 (.seerskin)")
            if (context !is Activity) {
                chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(chooser)
            return true
        }
    }

    data class ProfileSlot(
        val id: String,
        val name: String,
        val note: String,
        val updatedAt: String,
        val summaryText: String,
        val isBuiltinClean: Boolean = false,
        val filePath: String = "",
    )

    private val lock = Any()
    private val profilesDir: File by lazy { File(context.filesDir, "profiles").apply { mkdirs() } }
    private val indexFile: File by lazy { File(profilesDir, "profiles_index.json") }

    private fun nowStr(): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    private fun cleanOfficialSlot(): ProfileSlot = ProfileSlot(
        id = CLEAN_OFFICIAL_ID,
        name = CLEAN_OFFICIAL_NAME,
        note = "清空全部精灵换肤、装扮与模式修改，一键回到官服纯净状态",
        updatedAt = "",
        summaryText = "官服纯净基线 · 零修改",
        isBuiltinClean = true,
        filePath = "",
    )

    private fun loadUserSlotsInternal(): MutableList<ProfileSlot> {
        if (!indexFile.isFile) return mutableListOf()
        return try {
            val arr = JSONArray(indexFile.readText(Charsets.UTF_8))
            val out = ArrayList<ProfileSlot>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val id = o.optString("id", "").trim()
                if (id.isEmpty() || id == CLEAN_OFFICIAL_ID) continue
                val f = File(profilesDir, "$id.seerskin")
                if (!f.isFile) continue
                out.add(
                    ProfileSlot(
                        id = id,
                        name = o.optString("name", "未命名方案"),
                        note = o.optString("note", ""),
                        updatedAt = o.optString("updatedAt", ""),
                        summaryText = o.optString("summaryText", ""),
                        isBuiltinClean = false,
                        filePath = f.absolutePath,
                    )
                )
            }
            out
        } catch (_: Throwable) {
            mutableListOf()
        }
    }

    private fun saveUserSlotsInternal(slots: List<ProfileSlot>) {
        val arr = JSONArray()
        for (s in slots) {
            if (s.isBuiltinClean) continue
            arr.put(
                JSONObject().apply {
                    put("id", s.id)
                    put("name", s.name)
                    put("note", s.note)
                    put("updatedAt", s.updatedAt)
                    put("summaryText", s.summaryText)
                }
            )
        }
        val tmp = File(profilesDir, ".profiles_index.tmp")
        tmp.writeText(arr.toString(2), Charsets.UTF_8)
        if (!tmp.renameTo(indexFile)) {
            tmp.copyTo(indexFile, overwrite = true)
            tmp.delete()
        }
    }

    /**
     * List all available profiles. Index 0 is always the built-in clean official slot.
     */
    fun listProfiles(): List<ProfileSlot> = synchronized(lock) {
        val userSlots = loadUserSlotsInternal().sortedByDescending { it.updatedAt }
        listOf(cleanOfficialSlot()) + userSlots
    }

    /**
     * Snapshot the currently active skins + styles/modes into a reusable `.seerskin` profile slot.
     */
    fun saveCurrentAsProfile(
        name: String,
        note: String = "",
        overwriteId: String? = null,
    ): ProfileSlot = synchronized(lock) {
        val cleanName = name.trim().ifEmpty { "我的整装方案" }.take(40)
        val cleanNote = note.trim().take(200)
        val targetId = overwriteId
            ?.trim()
            ?.takeIf { it.isNotEmpty() && it != CLEAN_OFFICIAL_ID }
            ?: "pf_${System.currentTimeMillis()}_${UUID.randomUUID().toString().take(4)}"

        // Export via ThemePackEngine so schema `seerskin_theme_v1` stays 100% cross-platform compatible
        val (exportedFile, rawSummary) = themePackEngine.exportCurrentThemePack(
            name = cleanName,
            note = cleanNote,
        )
        val profileFile = File(profilesDir, "$targetId.seerskin")

        // Enrich `.seerskin` ZIP with live Android `swap` (`skinPid`) records if ThemePackEngine missed them
        val finalSummary = enrichAndCopyThemeZip(exportedFile, profileFile, rawSummary)
        // Clean up the transient export file under theme_packs/ so user's share folder stays tidy
        if (exportedFile.absolutePath != profileFile.absolutePath) {
            runCatching { exportedFile.delete() }
        }

        val slot = ProfileSlot(
            id = targetId,
            name = cleanName,
            note = cleanNote,
            updatedAt = nowStr(),
            summaryText = buildSummaryText(finalSummary),
            isBuiltinClean = false,
            filePath = profileFile.absolutePath,
        )

        val list = loadUserSlotsInternal()
        list.removeAll { it.id == targetId }
        list.add(0, slot)
        saveUserSlotsInternal(list)
        slot
    }

    /**
     * Atomically switch to a saved profile (or clean official state):
     * 1) Cleanly restores all current pet swaps + modes/style changes;
     * 2) If target is not `__clean_official__`, applies the target `.seerskin` package in one go.
     */
    fun switchToProfile(
        id: String,
        onProgress: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (id != CLEAN_OFFICIAL_ID) {
            val f = File(profilesDir, "$id.seerskin")
            require(f.isFile) { "未找到方案文件（id=$id），可能已被删除" }
        }

        val activeSwaps = skinEngine.loadActiveSwaps()
        if (activeSwaps.isNotEmpty()) {
            onProgress("正在还原当前 ${activeSwaps.size} 项精灵换肤记录...")
            skinEngine.restore(onlyPid = null, log = onProgress)
        } else {
            onProgress("当前无精灵换肤残留，跳过还原...")
        }

        val activeModes = modesEngine.loadActiveModes()
        if (activeModes.isNotEmpty()) {
            onProgress("正在清空当前 ${activeModes.size} 项装扮/模式修改...")
            modesEngine.restoreAllModes(log = onProgress)
        } else {
            onProgress("当前无装扮/模式残留，跳过还原...")
        }

        if (id == CLEAN_OFFICIAL_ID) {
            onProgress("已恢复至纯净官版！")
            return@synchronized "已一键切换至「$CLEAN_OFFICIAL_NAME」，重启游戏即享官服纯净状态！"
        }

        val slot = loadUserSlotsInternal().firstOrNull { it.id == id }
        val label = slot?.name ?: id
        val file = File(profilesDir, "$id.seerskin")
        onProgress("正在整套应用方案「$label」...")
        val appliedMsg = themePackEngine.importAndApplyFromUri(Uri.fromFile(file), log = onProgress)
        "已切换整装方案「$label」：$appliedMsg（重启游戏生效）"
    }

    fun renameProfile(id: String, newName: String): Boolean = synchronized(lock) {
        if (id == CLEAN_OFFICIAL_ID) return false
        val clean = newName.trim().take(40)
        if (clean.isEmpty()) return false
        val list = loadUserSlotsInternal()
        val idx = list.indexOfFirst { it.id == id }
        if (idx < 0) return false
        list[idx] = list[idx].copy(name = clean, updatedAt = nowStr())
        saveUserSlotsInternal(list)
        true
    }

    fun deleteProfile(id: String): Boolean = synchronized(lock) {
        if (id == CLEAN_OFFICIAL_ID) return false
        val list = loadUserSlotsInternal()
        val removed = list.removeAll { it.id == id }
        val f = File(profilesDir, "$id.seerskin")
        val deletedFile = if (f.isFile) f.delete() else false
        if (removed) saveUserSlotsInternal(list)
        removed || deletedFile
    }

    fun getProfileFile(id: String): File? = synchronized(lock) {
        if (id == CLEAN_OFFICIAL_ID) return null
        File(profilesDir, "$id.seerskin").takeIf { it.isFile }
    }

    private fun enrichAndCopyThemeZip(
        srcZip: File,
        dstZip: File,
        fallbackSummary: ThemePackEngine.ThemePackSummary,
    ): ThemePackEngine.ThemePackSummary {
        val swaps = skinEngine.loadActiveSwaps()
        val androidSwaps = swaps.filter { it.kind == "swap" && it.pkg == AndroidSkinEngine.PET_PKG }
        if (androidSwaps.isEmpty()) {
            srcZip.copyTo(dstZip, overwrite = true)
            return fallbackSummary
        }

        val entries = LinkedHashMap<String, ByteArray>()
        ZipInputStream(srcZip.inputStream().buffered()).use { zis ->
            while (true) {
                val e = zis.nextEntry ?: break
                if (!e.isDirectory) {
                    val baos = ByteArrayOutputStream()
                    zis.copyTo(baos)
                    entries[e.name] = baos.toByteArray()
                }
                zis.closeEntry()
            }
        }
        val themeBytes = entries["theme.json"]
        if (themeBytes == null) {
            srcZip.copyTo(dstZip, overwrite = true)
            return fallbackSummary
        }
        val root = JSONObject(String(themeBytes, Charsets.UTF_8))
        val petSwapsArr = root.optJSONArray("pet_swaps") ?: JSONArray().also { root.put("pet_swaps", it) }
        val existingPairs = HashSet<String>()
        for (i in 0 until petSwapsArr.length()) {
            val o = petSwapsArr.optJSONObject(i) ?: continue
            existingPairs.add("${o.optString("target_pid")}:${o.optString("source_pid")}")
        }
        val headPids = swaps.filter { it.pkg == AndroidSkinEngine.HEAD_PKG }.map { it.targetPid }.toSet()
        for (r in androidSwaps) {
            val extra = runCatching { JSONObject(r.extraJson) }.getOrNull() ?: JSONObject()
            val srcPid = extra.optString("skinPid", "").ifEmpty { extra.optString("sourcePid", "") }
            if (srcPid.isEmpty()) continue
            val pairKey = "${r.targetPid}:$srcPid"
            if (existingPairs.add(pairKey)) {
                petSwapsArr.put(
                    JSONObject().apply {
                        put("target_pid", r.targetPid)
                        put("source_pid", srcPid)
                        put("sync_head", r.targetPid in headPids)
                        put("label", r.skinLabel)
                    }
                )
            }
        }
        entries["theme.json"] = root.toString(2).toByteArray(Charsets.UTF_8)

        ZipOutputStream(dstZip.outputStream().buffered()).use { zos ->
            for ((arc, bytes) in entries) {
                zos.putNextEntry(ZipEntry(arc))
                zos.write(bytes)
                zos.closeEntry()
            }
        }
        return themePackEngine.summarize(root)
    }

    private fun buildSummaryText(s: ThemePackEngine.ThemePackSummary): String {
        val parts = ArrayList<String>()
        if (s.petSwapCount > 0) parts.add("换肤 ${s.petSwapCount}")
        if (s.builtinCount > 0) parts.add("内置 ${s.builtinCount}")
        if (s.hasBattleResult) parts.add("结算排版")
        if (s.dynamicBindCount > 0) parts.add("动态装扮 ${s.dynamicBindCount}")
        if (s.mintmarkCount > 0) parts.add("刻印 ${s.mintmarkCount}")
        if (s.customImageCount > 0) parts.add("壁纸 ${s.customImageCount}")
        if (s.hasTakeoffSkip) parts.add("起飞加速")
        return if (parts.isEmpty()) "空方案（等同纯净官版）" else parts.joinToString(" · ")
    }
}

/**
 * Drop-in Compose card for the top of 「管理 → 已生效」:
 * save current outfit as a profile, one-tap switch profiles (or clean official), rename, overwrite, share, delete.
 */
@Composable
fun ProfileSwitcherCard(
    profiles: List<ProfileManager.ProfileSlot>,
    busy: Boolean = false,
    activeProfileId: String? = null,
    onSaveCurrent: (name: String, note: String, overwriteId: String?) -> Unit,
    onSwitch: (ProfileManager.ProfileSlot) -> Unit,
    onRename: (id: String, newName: String) -> Unit,
    onShare: (ProfileManager.ProfileSlot) -> Unit,
    onDelete: (ProfileManager.ProfileSlot) -> Unit,
    modifier: Modifier = Modifier,
) {
    var showSaveDialog by remember { mutableStateOf(false) }
    var saveName by remember { mutableStateOf("") }
    var saveNote by remember { mutableStateOf("") }
    var overwriteTargetId by remember { mutableStateOf<String?>(null) }

    var pendingSwitchSlot by remember { mutableStateOf<ProfileManager.ProfileSlot?>(null) }
    var renameSlot by remember { mutableStateOf<ProfileManager.ProfileSlot?>(null) }
    var renameInput by remember { mutableStateOf("") }
    var deleteSlot by remember { mutableStateOf<ProfileManager.ProfileSlot?>(null) }

    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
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
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.weight(1f),
                ) {
                    Icon(
                        imageVector = Icons.Default.AutoAwesome,
                        contentDescription = null,
                        tint = AccentTeal,
                        modifier = Modifier.size(18.dp),
                    )
                    Column {
                        Text(
                            text = "本地整装方案 · 一键秒切",
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.5.sp,
                            color = TextPrimary,
                        )
                        Text(
                            text = "将当前全部换肤与装扮打包成多套预设，随时一键切换或发群",
                            fontSize = 11.sp,
                            color = TextSec,
                        )
                    }
                }
                Spacer(Modifier.width(8.dp))
                FilledTonalButton(
                    onClick = {
                        overwriteTargetId = null
                        saveName = ""
                        saveNote = ""
                        showSaveDialog = true
                    },
                    enabled = !busy,
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                    colors = ButtonDefaults.filledTonalButtonColors(
                        containerColor = AccentBlue.copy(alpha = 0.22f),
                        contentColor = TextAccentPill,
                    ),
                ) {
                    Icon(Icons.Default.Add, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("保存当前", fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                }
            }

            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                profiles.forEach { slot ->
                    val isSelected = activeProfileId == slot.id
                    var menuOpen by remember(slot.id) { mutableStateOf(false) }

                    Surface(
                        shape = RoundedCornerShape(12.dp),
                        color = if (slot.isBuiltinClean) AccentEmerald.copy(alpha = 0.08f) else BgElev,
                        border = BorderStroke(
                            width = 1.dp,
                            color = when {
                                isSelected -> AccentTeal
                                slot.isBuiltinClean -> AccentEmerald.copy(alpha = 0.45f)
                                else -> BorderBlue
                            },
                        ),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 12.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                                ) {
                                    Text(
                                        text = slot.name,
                                        fontWeight = FontWeight.SemiBold,
                                        fontSize = 13.5.sp,
                                        color = if (slot.isBuiltinClean) AccentEmerald else TextPrimary,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.weight(1f, fill = false),
                                    )
                                    if (isSelected) {
                                        Box(
                                            modifier = Modifier
                                                .background(BgAccentPill, RoundedCornerShape(999.dp))
                                                .padding(horizontal = 6.dp, vertical = 2.dp),
                                        ) {
                                            Text(
                                                text = "当前",
                                                fontSize = 10.sp,
                                                fontWeight = FontWeight.Bold,
                                                color = TextAccentPill,
                                            )
                                        }
                                    }
                                }
                                if (slot.summaryText.isNotEmpty()) {
                                    Text(
                                        text = slot.summaryText,
                                        fontSize = 11.5.sp,
                                        color = TextSec,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                                if (slot.note.isNotEmpty() || slot.updatedAt.isNotEmpty()) {
                                    val sub = buildString {
                                        if (slot.note.isNotEmpty()) append(slot.note)
                                        if (slot.updatedAt.isNotEmpty()) {
                                            if (isNotEmpty()) append(" · ")
                                            append(slot.updatedAt.take(16))
                                        }
                                    }
                                    Text(
                                        text = sub,
                                        fontSize = 10.5.sp,
                                        color = TextSec.copy(alpha = 0.8f),
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                            }

                            Button(
                                onClick = { pendingSwitchSlot = slot },
                                enabled = !busy,
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (slot.isBuiltinClean) AccentEmerald else AccentBlue,
                                    contentColor = Color.White,
                                ),
                                shape = RoundedCornerShape(10.dp),
                            ) {
                                Icon(
                                    imageVector = Icons.Default.SwapHoriz,
                                    contentDescription = null,
                                    modifier = Modifier.size(15.dp),
                                )
                                Spacer(Modifier.width(4.dp))
                                Text(
                                    text = if (slot.isBuiltinClean) "清空" else "秒切",
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                )
                            }

                            if (!slot.isBuiltinClean) {
                                Box {
                                    IconButton(
                                        onClick = { menuOpen = true },
                                        enabled = !busy,
                                        modifier = Modifier.size(32.dp),
                                    ) {
                                        Icon(
                                            imageVector = Icons.Default.MoreVert,
                                            contentDescription = "更多操作",
                                            tint = TextSec,
                                            modifier = Modifier.size(18.dp),
                                        )
                                    }
                                    DropdownMenu(
                                        expanded = menuOpen,
                                        onDismissRequest = { menuOpen = false },
                                    ) {
                                        DropdownMenuItem(
                                            text = { Text("用当前配置覆盖更新") },
                                            onClick = {
                                                menuOpen = false
                                                overwriteTargetId = slot.id
                                                saveName = slot.name
                                                saveNote = slot.note
                                                showSaveDialog = true
                                            },
                                        )
                                        DropdownMenuItem(
                                            text = { Text("重命名方案") },
                                            onClick = {
                                                menuOpen = false
                                                renameSlot = slot
                                                renameInput = slot.name
                                            },
                                        )
                                        DropdownMenuItem(
                                            text = { Text("分享 .seerskin 发群") },
                                            leadingIcon = {
                                                Icon(Icons.Default.Share, contentDescription = null, modifier = Modifier.size(16.dp))
                                            },
                                            onClick = {
                                                menuOpen = false
                                                onShare(slot)
                                            },
                                        )
                                        DropdownMenuItem(
                                            text = { Text("删除方案", color = AccentDanger) },
                                            onClick = {
                                                menuOpen = false
                                                deleteSlot = slot
                                            },
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // Save / Overwrite Profile Dialog
    if (showSaveDialog) {
        val isOverwrite = overwriteTargetId != null
        AlertDialog(
            onDismissRequest = { showSaveDialog = false },
            containerColor = BgCard,
            title = {
                Text(
                    text = if (isOverwrite) "覆盖更新整装方案" else "保存当前为整装方案",
                    color = TextPrimary,
                    fontWeight = FontWeight.Bold,
                )
            },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(
                        text = "会把当前已生效的精灵换肤、内置皮肤、结算排版、动态装扮、刻印品质与壁纸打包进本地方案槽。",
                        fontSize = 12.sp,
                        color = TextSec,
                    )
                    OutlinedTextField(
                        value = saveName,
                        onValueChange = { saveName = it.take(40) },
                        label = { Text("方案名称") },
                        placeholder = { Text("例如：巅峰主力队 / 暗夜星云整装") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = saveNote,
                        onValueChange = { saveNote = it.take(200) },
                        label = { Text("备注（可选）") },
                        placeholder = { Text("记录方案用途或包含的皮肤亮点") },
                        maxLines = 2,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        val finalName = saveName.trim().ifEmpty { "整装方案 ${profiles.size}" }
                        showSaveDialog = false
                        onSaveCurrent(finalName, saveNote.trim(), overwriteTargetId)
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = AccentBlue),
                ) {
                    Text(if (isOverwrite) "确认覆盖" else "保存方案")
                }
            },
            dismissButton = {
                TextButton(onClick = { showSaveDialog = false }) {
                    Text("取消", color = TextSec)
                }
            },
        )
    }

    // Confirm Switch Dialog
    pendingSwitchSlot?.let { slot ->
        AlertDialog(
            onDismissRequest = { pendingSwitchSlot = null },
            containerColor = BgCard,
            title = {
                Text(
                    text = if (slot.isBuiltinClean) "一键切换纯净官版？" else "切换整装方案「${slot.name}」？",
                    color = TextPrimary,
                    fontWeight = FontWeight.Bold,
                )
            },
            text = {
                Text(
                    text = if (slot.isBuiltinClean) {
                        "将先逐字节还原当前全部精灵换肤与装扮/模式修改，回到官服纯净状态（不会删除你已保存的本地方案）。"
                    } else {
                        "将自动先清空当前全部修改，再整套应用「${slot.name}」（${slot.summaryText}）。切换完成后重启赛尔号生效。"
                    },
                    fontSize = 12.5.sp,
                    color = TextSec,
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        val target = slot
                        pendingSwitchSlot = null
                        onSwitch(target)
                    },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (slot.isBuiltinClean) AccentAmber else AccentBlue,
                    ),
                ) {
                    Text(if (slot.isBuiltinClean) "确认清空" else "立即切换")
                }
            },
            dismissButton = {
                TextButton(onClick = { pendingSwitchSlot = null }) {
                    Text("取消", color = TextSec)
                }
            },
        )
    }

    // Rename Dialog
    renameSlot?.let { slot ->
        AlertDialog(
            onDismissRequest = { renameSlot = null },
            containerColor = BgCard,
            title = { Text("重命名方案", color = TextPrimary, fontWeight = FontWeight.Bold) },
            text = {
                OutlinedTextField(
                    value = renameInput,
                    onValueChange = { renameInput = it.take(40) },
                    label = { Text("新名称") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        val nn = renameInput.trim()
                        if (nn.isNotEmpty()) onRename(slot.id, nn)
                        renameSlot = null
                    },
                ) {
                    Text("保存")
                }
            },
            dismissButton = {
                TextButton(onClick = { renameSlot = null }) {
                    Text("取消", color = TextSec)
                }
            },
        )
    }

    // Delete Confirm Dialog
    deleteSlot?.let { slot ->
        AlertDialog(
            onDismissRequest = { deleteSlot = null },
            containerColor = BgCard,
            title = { Text("删除方案「${slot.name}」？", color = TextPrimary, fontWeight = FontWeight.Bold) },
            text = {
                Text(
                    text = "仅删除该本地整装方案文件，不会影响当前游戏里已经生效的换肤。",
                    fontSize = 12.5.sp,
                    color = TextSec,
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        val target = slot
                        deleteSlot = null
                        onDelete(target)
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = AccentDanger),
                ) {
                    Text("删除")
                }
            },
            dismissButton = {
                TextButton(onClick = { deleteSlot = null }) {
                    Text("取消", color = TextSec)
                }
            },
        )
    }
}
