package com.minakami.seerskin.core

import android.content.Context
import android.graphics.BitmapFactory
import android.net.Uri
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

/**
 * Cross-platform `.seerskin` Theme Share Pack Engine (schema `seerskin_theme_v1`),
 * 100% compatible with PC `core/theme_pack.py`!
 * Exports/imports only lightweight JSON recipes + user-provided PNG overlays/wallpapers
 * (NEVER official game bundles).
 */
class ThemePackEngine(
    private val context: Context,
    private val skinEngine: AndroidSkinEngine,
    private val modesEngine: ModesEngine,
) {
    companion object {
        const val SCHEMA = "seerskin_theme_v1"
    }

    data class ThemePackSummary(
        val name: String,
        val author: String,
        val note: String,
        val sourcePlatform: String,
        val petSwapCount: Int,
        val builtinCount: Int,
        val hasBattleResult: Boolean,
        val mintmarkCount: Int,
        val dynamicBindCount: Int,
        val customImageCount: Int,
        val hasTakeoffSkip: Boolean,
    )

    fun exportDir(): File = File(context.filesDir, "theme_packs").apply { mkdirs() }

    /**
     * Export current Android active setup into a shareable `.seerskin` file in [exportDir].
     */
    fun exportCurrentThemePack(
        name: String,
        author: String = "",
        note: String = "",
    ): Pair<File, ThemePackSummary> {
        val cleanName = name.trim().ifEmpty { "我的 SeerSkin 主题包" }.take(60)
        val swaps = skinEngine.loadActiveSwaps()
        val modes = modesEngine.loadActiveModes()
        val assetBlobs = LinkedHashMap<String, ByteArray>()

        val petSwapsArr = JSONArray()
        val builtinArr = JSONArray()
        val seenSwap = HashSet<String>()
        val seenBuiltin = HashSet<String>()

        for (r in swaps) {
            val extra = try { JSONObject(r.extraJson) } catch (_: Throwable) { JSONObject() }
            if (r.kind == "pet_swap") {
                val srcPid = extra.optString("sourcePid", "")
                val k = "${r.targetPid}:$srcPid"
                if (srcPid.isNotEmpty() && seenSwap.add(k)) {
                    petSwapsArr.put(
                        JSONObject().apply {
                            put("target_pid", r.targetPid)
                            put("source_pid", srcPid)
                            put("sync_head", true)
                            put("label", r.skinLabel)
                        }
                    )
                }
            } else if (r.kind == "builtin") {
                val bid = extra.optString("skinId", "")
                val k = "$bid:${r.targetPid}"
                if (bid.isNotEmpty() && seenBuiltin.add(k)) {
                    builtinArr.put(
                        JSONObject().apply {
                            put("skin_id", bid)
                            put("target_pid", r.targetPid)
                            put("sync_head", true)
                            put("label", r.skinLabel)
                        }
                    )
                }
            }
        }

        var battleResultObj: JSONObject? = null
        val mintmarksArr = JSONArray()
        val dynBindsArr = JSONArray()
        val customImgsArr = JSONArray()
        var takeoffSkip = false
        var imgIdx = 0

        for (m in modes) {
            val p = try { JSONObject(m.paramsJson) } catch (_: Throwable) { JSONObject() }
            when (m.kind) {
                "style_battle_result" -> {
                    val layStr = p.optString("layoutJson", "")
                    if (layStr.isNotEmpty()) {
                        battleResultObj = JSONObject().apply {
                            put("layout", JSONObject(layStr))
                        }
                    }
                }
                "style_mintmark_rarity" -> {
                    val id = m.targetKey.toIntOrNull() ?: 0
                    val rar = p.optInt("rarity", 5)
                    if (id > 0) {
                        mintmarksArr.put(
                            JSONObject().apply {
                                put("id", id)
                                put("name", m.label)
                                put("rarity", rar)
                            }
                        )
                    }
                }
                "style_dynamic_bind" -> {
                    val cat = p.optString("category", "")
                    val iid = p.optString("iconId", "")
                    val sk = p.optString("spineKey", "")
                    if (cat.isNotEmpty() && iid.isNotEmpty() && sk.isNotEmpty()) {
                        dynBindsArr.put(
                            JSONObject().apply {
                                put("category", cat)
                                put("icon_id", iid)
                                put("spine_key", sk)
                                put("name", m.label)
                            }
                        )
                    }
                }
                "style_battle_scene", "style_lobby_bg" -> {
                    val pngPath = p.optString("pngPath", "")
                    val f = pngPath.takeIf { it.isNotEmpty() }?.let { File(it) }
                    if (f != null && f.isFile) {
                        val arc = "assets/img_${imgIdx++}.png"
                        assetBlobs[arc] = f.readBytes()
                        customImgsArr.put(
                            JSONObject().apply {
                                put("kind", if (m.kind == "style_battle_scene") "battle_scene" else "lobby_bg")
                                put("target_key", m.targetKey)
                                put("file", arc)
                                put("label", m.label)
                            }
                        )
                    }
                }
                "style_video" -> {
                    if (m.targetKey == "game_videos_login_loop_5" && p.optDouble("speedOnly", 0.0) > 1.0) {
                        takeoffSkip = true
                    }
                }
            }
        }

        val now = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())
        val root = JSONObject().apply {
            put("schema", SCHEMA)
            put("name", cleanName)
            put("author", author.trim().take(40))
            put("note", note.trim().take(300))
            put("created_at", now)
            put("source_platform", "android")
            put("pet_swaps", petSwapsArr)
            put("builtin_skins", builtinArr)
            if (battleResultObj != null) put("battle_result", battleResultObj)
            put("mintmark_rarities", mintmarksArr)
            put("dynamic_binds", dynBindsArr)
            put("custom_images", customImgsArr)
            put("takeoff_fast_skip", takeoffSkip)
        }

        val safeStem = cleanName.replace(Regex("[^A-Za-z0-9\\u4e00-\\u9fa5_.-]"), "_").ifEmpty { "SeerSkin_Theme" }
        val outFile = File(exportDir(), "$safeStem.seerskin")
        ZipOutputStream(outFile.outputStream().buffered()).use { zos ->
            zos.putNextEntry(ZipEntry("theme.json"))
            zos.write(root.toString(2).toByteArray(Charsets.UTF_8))
            zos.closeEntry()
            for ((arc, bytes) in assetBlobs) {
                zos.putNextEntry(ZipEntry(arc))
                zos.write(bytes)
                zos.closeEntry()
            }
        }
        return outFile to summarize(root)
    }

    fun summarize(root: JSONObject): ThemePackSummary = ThemePackSummary(
        name = root.optString("name", "未命名主题包"),
        author = root.optString("author", ""),
        note = root.optString("note", ""),
        sourcePlatform = root.optString("source_platform", "unknown"),
        petSwapCount = root.optJSONArray("pet_swaps")?.length() ?: 0,
        builtinCount = root.optJSONArray("builtin_skins")?.length() ?: 0,
        hasBattleResult = root.optJSONObject("battle_result") != null,
        mintmarkCount = root.optJSONArray("mintmark_rarities")?.length() ?: 0,
        dynamicBindCount = root.optJSONArray("dynamic_binds")?.length() ?: 0,
        customImageCount = root.optJSONArray("custom_images")?.length() ?: 0,
        hasTakeoffSkip = root.optBoolean("takeoff_fast_skip", false),
    )

    /**
     * Import and apply a `.seerskin` theme pack selected from Android file picker (created on PC or Android).
     */
    fun importAndApplyFromUri(uri: Uri, log: (String) -> Unit = {}): String {
        val rawZip = context.contentResolver.openInputStream(uri)?.use { it.readBytes() }
            ?: throw IllegalStateException("无法读取所选 .seerskin 主题包")
        val entries = LinkedHashMap<String, ByteArray>()
        ZipInputStream(rawZip.inputStream()).use { zis ->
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
            ?: throw IllegalArgumentException("不是有效的 .seerskin 主题包（缺少 theme.json）")
        val root = JSONObject(String(themeBytes, Charsets.UTF_8))
        require(root.optString("schema") == SCHEMA) { "不支持的主题包版本：${root.optString("schema")}" }

        var okCnt = 0
        var skipCnt = 0

        // 1. Built-in author skins
        root.optJSONArray("builtin_skins")?.let { arr ->
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val sid = o.optString("skin_id", "")
                if (sid.isNotEmpty()) {
                    try {
                        skinEngine.applyBuiltinSkin(sid, syncHead = o.optBoolean("sync_head", true), log = log)
                        okCnt++
                    } catch (e: Throwable) {
                        log("[主题包] 跳过内置皮肤 $sid: ${e.message}")
                        skipCnt++
                    }
                }
            }
        }

        // 2. Pet swaps
        root.optJSONArray("pet_swaps")?.let { arr ->
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val tpid = o.optString("target_pid", "")
                val spid = o.optString("source_pid", "")
                if (tpid.isNotEmpty() && spid.isNotEmpty()) {
                    try {
                        skinEngine.swapPets(listOf(tpid to spid), syncHead = o.optBoolean("sync_head", true), log = log)
                        okCnt++
                    } catch (e: Throwable) {
                        log("[主题包] 跳过换肤 #$tpid: ${e.message}")
                        skipCnt++
                    }
                }
            }
        }

        // 3. Battle result layout + overlay PNG
        root.optJSONObject("battle_result")?.let { br ->
            val layObj = br.optJSONObject("layout")
            if (layObj != null) {
                try {
                    val lay = BattleResultPatcher.layoutFromJson(layObj)
                    val ovArc = br.optString("overlay_file", "")
                    val ovBytes = if (ovArc.isNotEmpty()) entries[ovArc] else null
                    modesEngine.applyBattleResultLayout(lay, overrideOverlayPngBytes = ovBytes, log = log)
                    okCnt++
                } catch (e: Throwable) {
                    log("[主题包] 跳过战斗结算排版: ${e.message}")
                    skipCnt++
                }
            }
        }

        // 4. Dynamic binds
        root.optJSONArray("dynamic_binds")?.let { arr ->
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val cat = o.optString("category", "")
                val iid = o.optString("icon_id", "")
                val sk = o.optString("spine_key", "")
                if (cat.isNotEmpty() && iid.isNotEmpty() && sk.isNotEmpty()) {
                    try {
                        modesEngine.bindProfileDynamicSpine(cat, iid, o.optString("name", iid), sk, sk, log = log)
                        okCnt++
                    } catch (e: Throwable) {
                        log("[主题包] 跳过动态装扮 $iid: ${e.message}")
                        skipCnt++
                    }
                }
            }
        }

        // 5. Mintmark rarities
        root.optJSONArray("mintmark_rarities")?.let { arr ->
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val mid = o.optInt("id", 0)
                val rar = o.optInt("rarity", 5)
                if (mid > 0) {
                    try {
                        modesEngine.setMintmarkRarity(mid, o.optString("name", "#$mid"), rar, listOf(mid), syncSameName = true, log = log)
                        okCnt++
                    } catch (e: Throwable) {
                        skipCnt++
                    }
                }
            }
        }

        // 6. Custom wallpapers
        root.optJSONArray("custom_images")?.let { arr ->
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val kind = o.optString("kind", "")
                val tkey = o.optString("target_key", "")
                val arc = o.optString("file", "")
                val imgBytes = entries[arc] ?: continue
                val bmp = BitmapFactory.decodeByteArray(imgBytes, 0, imgBytes.size) ?: continue
                try {
                    when (kind) {
                        "battle_scene" -> {
                            modesEngine.replaceBattleSceneBg(bmp, log = log)
                            okCnt++
                        }
                        "lobby_bg" -> {
                            if (tkey.isNotEmpty()) {
                                modesEngine.replaceLobbyBgWallpaper(tkey, bmp, log = log)
                                okCnt++
                            }
                        }
                    }
                } catch (e: Throwable) {
                    log("[主题包] 跳过壁纸 $tkey: ${e.message}")
                    skipCnt++
                } finally {
                    if (!bmp.isRecycled) bmp.recycle()
                }
            }
        }

        // 7. Login takeoff fast skip
        if (root.optBoolean("takeoff_fast_skip", false)) {
            try {
                modesEngine.applyTakeoffFastSkip(10.0, log = log)
                okCnt++
            } catch (_: Throwable) {
                skipCnt++
            }
        }

        val tName = root.optString("name", "主题包")
        return "主题包「$tName」已生效 $okCnt 项" + if (skipCnt > 0) "（跳过 $skipCnt 项）" else "！"
    }
}
