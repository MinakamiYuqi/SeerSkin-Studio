package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.provider.OpenableColumns
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * High-speed Batch Image Importer by Filename / Chinese Name (按文件名/中文名批量替换散装图包).
 *
 * Supports 4 high-frequency asset categories:
 *  - `pet_type`: 142 single & dual element icons (`art_ui_pettype`), matched by ID or CN name (e.g. `草.png`, `圣灵.png`)
 *  - `emoticon`: game chat emojis (`art_ui_expression`), matched by icon ID (`1_1`, `208`) or CN name
 *  - `headframe`: player avatar frames (`art_ui_avatar_frame`) + battle exclusive headframes (`art_ui_battleeffect_headframe`)
 *  - `mintmark`: 3,848+ mintmark icons (`art_ui_assets_countermark_icon_*`), matched by ID or CN name
 *
 * Groups all matched entries by target UnityFS bundle so each bundle is unpacked, patched,
 * ASTC-re-encoded and written ONCE, while syncing 100% compatible records into `active_modes.json`.
 */
class BatchImportEngine(
    private val context: Context,
    private val skinEngine: AndroidSkinEngine,
    private val modesEngine: ModesEngine,
) {
    companion object {
        const val CAT_PET_TYPE = "pet_type"
        const val CAT_EMOTICON = "emoticon"
        const val CAT_HEADFRAME = "headframe"
        const val CAT_MINTMARK = "mintmark"

        val CATEGORIES: List<BatchCategorySpec> = listOf(
            BatchCategorySpec(
                id = CAT_PET_TYPE,
                label = "🔥 属性图标 (142)",
                shortLabel = "属性图标",
                hint = "按属性 ID 或中文属性名自动匹配（对战顶栏 / 技能 / 背包全局生效）",
                exampleNames = "例：草.png、圣灵.png、光次元.png、1.png、prop.png",
            ),
            BatchCategorySpec(
                id = CAT_EMOTICON,
                label = "😄 游戏表情包",
                shortLabel = "表情包",
                hint = "按经典表情编号（1_1~1_24）、活动表情 ID 或中文名匹配",
                exampleNames = "例：1_1.png、208.png、让你两只手.png",
            ),
            BatchCategorySpec(
                id = CAT_HEADFRAME,
                label = "🖼️ 专属头像框",
                shortLabel = "头像框",
                hint = "同时兼容个人头像框与战斗专属头像框，按 ID、资源名或中文名匹配",
                exampleNames = "例：81.png、花蔓枝桠.png、headframe_101.png",
            ),
            BatchCategorySpec(
                id = CAT_MINTMARK,
                label = "💎 刻印图标",
                shortLabel = "刻印图标",
                hint = "按刻印编号或中文名匹配，自动按所属资源包合并一次写入",
                exampleNames = "例：40001.png、冠绝天下.png、泰坦之灵.png",
            ),
        )
    }

    data class BatchCategorySpec(
        val id: String,
        val label: String,
        val shortLabel: String,
        val hint: String,
        val exampleNames: String,
    )

    data class BatchMatchItem(
        val uri: Uri,
        val fileName: String,
        val stem: String,
        val matched: Boolean,
        val targetBundle: String = "",
        val targetSpriteName: String = "",
        val targetDisplayName: String = "",
        val modeCategory: String = "",
        val matchReason: String = "",
    )

    data class BatchApplyResult(
        val totalMatched: Int,
        val appliedCount: Int,
        val bundleCount: Int,
        val skippedCount: Int,
        val failedItems: List<String> = emptyList(),
        val summary: String,
    )

    private data class TargetEntry(
        val bundleName: String,
        val spriteName: String,
        val displayName: String,
        val modeCategory: String,
        val aliases: List<String>,
    )

    private val lock = Any()
    private val activeModesFile: File by lazy { File(context.filesDir, "active_modes.json") }
    private val customAssetsDir: File by lazy { File(context.filesDir, "modes_custom_assets").apply { mkdirs() } }
    private val backupRootDir: File by lazy { File(context.filesDir, "backup").apply { mkdirs() } }

    private fun nowStr(): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    private fun normalizeKey(raw: String): String =
        raw.trim()
            .lowercase()
            .replace(Regex("[\\s_\\-·•・()（）\\[\\]【】「」『』《》#]"), "")

    private fun resolveDisplayName(uri: Uri): String {
        try {
            context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                if (c.moveToFirst()) {
                    val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0) {
                        val name = c.getString(idx)
                        if (!name.isNullOrBlank()) return name
                    }
                }
            }
        } catch (_: Throwable) {
        }
        return uri.lastPathSegment?.substringAfterLast('/')?.ifBlank { null } ?: "image.png"
    }

    private fun buildTargetCatalog(category: String): List<TargetEntry> {
        return when (category) {
            CAT_PET_TYPE -> {
                val items = modesEngine.listBattleFxItems("pettype", query = "", limit = 300)
                items.map { it ->
                    val cn = it.title.substringAfter("「", "").substringBefore("」", "").trim()
                    val aliases = buildList {
                        add(it.spriteName)
                        if (cn.isNotEmpty()) {
                            add(cn)
                            add("${cn}属性")
                            add("${cn}系")
                            add(cn.replace("·", "").replace(" ", ""))
                        }
                    }
                    TargetEntry(
                        bundleName = it.bundleName,
                        spriteName = it.spriteName,
                        displayName = if (cn.isNotEmpty()) "「$cn」属性 (${it.spriteName})" else it.title,
                        modeCategory = "bfx_pettype",
                        aliases = aliases,
                    )
                }
            }
            CAT_EMOTICON -> {
                val snap = modesEngine.loadStyleStudioSnapshot()
                snap.emojis.map { em ->
                    val aliases = buildList {
                        add(em.iconId)
                        add("emoji_${em.iconId}")
                        add("emo_${em.iconId}")
                        if (em.name.isNotEmpty()) add(em.name)
                        if (em.iconId.startsWith("1_")) {
                            val num = em.iconId.removePrefix("1_")
                            add("经典表情$num")
                            add("表情$num")
                        }
                    }
                    TargetEntry(
                        bundleName = StyleTables.EXPRESSION_BUNDLE,
                        spriteName = em.iconId,
                        displayName = "${em.name} (${em.iconId})",
                        modeCategory = "emoji",
                        aliases = aliases,
                    )
                }
            }
            CAT_HEADFRAME -> {
                val out = ArrayList<TargetEntry>()
                // 1) Player profile avatar frames (art_ui_avatar_frame)
                val snap = modesEngine.loadStyleStudioSnapshot()
                for (fr in snap.avatarFrames) {
                    val aliases = buildList {
                        add(fr.iconId)
                        add("frame_${fr.iconId}")
                        add("avatar_frame_${fr.iconId}")
                        if (fr.name.isNotEmpty()) add(fr.name)
                    }
                    out.add(
                        TargetEntry(
                            bundleName = StyleTables.AVATAR_FRAME_BUNDLE,
                            spriteName = fr.iconId,
                            displayName = "个人头像框 · ${fr.name} (${fr.iconId})",
                            modeCategory = "avatar_frame",
                            aliases = aliases,
                        )
                    )
                }
                // 2) Battle exclusive headframes (art_ui_battleeffect_headframe)
                val bfx = modesEngine.listBattleFxItems("headframe", query = "", limit = 300)
                for (it in bfx) {
                    val cleanTitle = it.title.substringBefore(" (${it.spriteName})").trim()
                    val aliases = buildList {
                        add(it.spriteName)
                        if (cleanTitle.isNotEmpty() && cleanTitle != it.spriteName) add(cleanTitle)
                    }
                    out.add(
                        TargetEntry(
                            bundleName = it.bundleName,
                            spriteName = it.spriteName,
                            displayName = "战斗头像框 · ${it.title}",
                            modeCategory = "bfx_headframe",
                            aliases = aliases,
                        )
                    )
                }
                out
            }
            CAT_MINTMARK -> {
                val snap = modesEngine.loadStyleStudioSnapshot()
                snap.mintmarks.filter { it.iconBundle.isNotEmpty() }.map { mm ->
                    val aliases = buildList {
                        add(mm.id.toString())
                        add("mm_${mm.id}")
                        add("mintmark_${mm.id}")
                        if (mm.name.isNotEmpty()) add(mm.name)
                    }
                    TargetEntry(
                        bundleName = mm.iconBundle,
                        spriteName = mm.id.toString(),
                        displayName = "${mm.name} (#${mm.id})",
                        modeCategory = "mintmark_icon",
                        aliases = aliases,
                    )
                }
            }
            else -> emptyList()
        }
    }

    /**
     * Parse selected image URIs' filenames and match them against the chosen category's target items.
     * Matched items are sorted first, followed by unmatched items with human-readable reasons.
     */
    fun previewMatches(category: String, uris: List<Uri>): List<BatchMatchItem> {
        if (uris.isEmpty()) return emptyList()
        val catalog = buildTargetCatalog(category)

        // Build 3-tier lookup tables: exact spriteName (lowercase) -> exact alias (lowercase) -> normalized key
        val byExactSprite = LinkedHashMap<String, TargetEntry>()
        val byExactAlias = LinkedHashMap<String, TargetEntry>()
        val byNormAlias = LinkedHashMap<String, TargetEntry>()
        for (ent in catalog) {
            byExactSprite.putIfAbsent(ent.spriteName.lowercase(), ent)
            for (al in ent.aliases) {
                val low = al.trim().lowercase()
                if (low.isNotEmpty()) byExactAlias.putIfAbsent(low, ent)
                val nk = normalizeKey(al)
                if (nk.isNotEmpty()) byNormAlias.putIfAbsent(nk, ent)
            }
        }

        val results = ArrayList<BatchMatchItem>(uris.size)
        val seenTargets = HashSet<String>()

        for (uri in uris) {
            val fileName = resolveDisplayName(uri)
            val stem = fileName.substringBeforeLast('.').trim()
            if (stem.isEmpty()) {
                results.add(
                    BatchMatchItem(
                        uri = uri,
                        fileName = fileName,
                        stem = stem,
                        matched = false,
                        matchReason = "文件名为空，无法识别",
                    )
                )
                continue
            }

            val stemLow = stem.lowercase()
            val stemNorm = normalizeKey(stem)
            // Also try stripping common prefix/suffix noise like "属性_草" or "草_icon"
            val strippedSuffix = stemLow
                .removeSuffix("_icon")
                .removeSuffix("-icon")
                .removeSuffix("_img")
                .removePrefix("icon_")
                .removePrefix("type_")
                .removePrefix("pettype_")
                .trim()
            val strippedNorm = normalizeKey(strippedSuffix)

            val (hit, reason) = when {
                byExactSprite.containsKey(stemLow) -> byExactSprite[stemLow]!! to "精准 ID 匹配"
                byExactAlias.containsKey(stemLow) -> byExactAlias[stemLow]!! to "精准名称匹配"
                byExactSprite.containsKey(strippedSuffix) -> byExactSprite[strippedSuffix]!! to "去前后缀 ID 匹配"
                byExactAlias.containsKey(strippedSuffix) -> byExactAlias[strippedSuffix]!! to "去前后缀名称匹配"
                stemNorm.isNotEmpty() && byNormAlias.containsKey(stemNorm) -> byNormAlias[stemNorm]!! to "归一化中文名匹配"
                strippedNorm.isNotEmpty() && byNormAlias.containsKey(strippedNorm) -> byNormAlias[strippedNorm]!! to "模糊名称匹配"
                else -> null to ""
            }

            if (hit != null) {
                val targetKey = "${hit.bundleName}::${hit.spriteName}"
                val dupNote = if (!seenTargets.add(targetKey)) "（重复目标，后选生效）" else ""
                results.add(
                    BatchMatchItem(
                        uri = uri,
                        fileName = fileName,
                        stem = stem,
                        matched = true,
                        targetBundle = hit.bundleName,
                        targetSpriteName = hit.spriteName,
                        targetDisplayName = hit.displayName,
                        modeCategory = hit.modeCategory,
                        matchReason = reason + dupNote,
                    )
                )
            } else {
                results.add(
                    BatchMatchItem(
                        uri = uri,
                        fileName = fileName,
                        stem = stem,
                        matched = false,
                        matchReason = if (catalog.isEmpty()) {
                            "目标图集包尚未缓存或清单中无此分类资源"
                        } else {
                            "未找到与「$stem」匹配的 ID 或中文名"
                        },
                    )
                )
            }
        }

        // Matched first, unmatched after
        return results.sortedWith(compareByDescending<BatchMatchItem> { it.matched }.thenBy { it.fileName })
    }

    /**
     * Batch-apply all matched items grouped by target UnityFS bundle:
     * each bundle is unpacked, patched, ASTC-encoded, and written ONLY ONCE.
     */
    fun applyBatch(
        category: String,
        matches: List<BatchMatchItem>,
        onProgress: (String) -> Unit = {},
    ): BatchApplyResult = synchronized(lock) {
        val valid = matches.filter {
            it.matched && it.targetBundle.isNotEmpty() && it.targetSpriteName.isNotEmpty()
        }
        val skipped = matches.size - valid.size
        if (valid.isEmpty()) {
            return@synchronized BatchApplyResult(
                totalMatched = 0,
                appliedCount = 0,
                bundleCount = 0,
                skippedCount = skipped,
                summary = "没有可写入的匹配图片。",
            )
        }

        if (skinEngine.bridge.isGameRunning()) {
            onProgress("正在安全停止赛尔号进程...")
            runCatching { skinEngine.bridge.forceStopGame() }
            Thread.sleep(350)
        }

        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val activeModes = modesEngine.loadActiveModes()
        val grouped = valid.groupBy { it.targetBundle }
        val bundleUpdates = LinkedHashMap<String, Triple<String, String, Long>>()
        val updatedBundleMeta = LinkedHashMap<String, ModesEngine.ModeBundleRecord>()
        val failed = ArrayList<String>()
        var appliedCount = 0
        var bundleIdx = 0

        for ((bundleName, items) in grouped) {
            bundleIdx++
            onProgress("[$bundleIdx/${grouped.size}] 正在读取目标包 $bundleName（待合并 ${items.size} 张图）...")
            val bundleRec = lm.parsed.bundleByName[bundleName]
            if (bundleRec == null) {
                failed.add("$bundleName：清单中未找到该资源包")
                continue
            }

            try {
                // 1) Resolve pristine original bundle (with weekly-update refresh detection)
                val (pristineBytes, origFhash, origFcrc, origFsize) = readPristineBundle(bundleRec, activeModes, onProgress)

                // 2) Load existing active custom overrides in this SAME bundle so batch import stacks cleanly!
                val customRgbaMap = LinkedHashMap<String, StyleBundlePatcher.RgbaImage>()
                for (rec in activeModes) {
                    if (rec.kind == "style_atlas_img" || rec.kind == "style_namecard_img") {
                        val p = runCatching { JSONObject(rec.paramsJson) }.getOrNull() ?: continue
                        if (p.optString("bundleName") != bundleName) continue
                        val pngFile = File(p.optString("pngPath", ""))
                        if (!pngFile.isFile) continue
                        val existingBmp = BitmapFactory.decodeFile(pngFile.absolutePath) ?: continue
                        try {
                            customRgbaMap[p.optString("itemName", rec.targetKey)] = bitmapToRgbaImage(existingBmp)
                        } finally {
                            if (!existingBmp.isRecycled) existingBmp.recycle()
                        }
                    }
                }

                // 3) Decode newly selected URIs, persist custom PNG caches, and merge into customRgbaMap
                val newlyApplied = ArrayList<Pair<BatchMatchItem, File>>()
                for (item in items) {
                    val bmp = decodeUriBitmap(item.uri)
                    if (bmp == null) {
                        failed.add("${item.fileName}：无法解码图片内容")
                        continue
                    }
                    try {
                        val savedPng = saveCustomPng("style_batch_${item.modeCategory}_${item.targetSpriteName}", bmp)
                        customRgbaMap[item.targetSpriteName] = bitmapToRgbaImage(bmp)
                        newlyApplied.add(item to savedPng)
                    } finally {
                        if (!bmp.isRecycled) bmp.recycle()
                    }
                }
                if (newlyApplied.isEmpty()) continue

                // 4) Patch ALL sprites in this bundle in ONE single unpack/encode/repack pass!
                onProgress("[$bundleIdx/${grouped.size}] 正在单次合批回编 $bundleName（共 ${customRgbaMap.size} 项贴图）...")
                val patchedBytes = StyleBundlePatcher.patchSpritesOrTexturesInBundle(
                    origBundleBytes = pristineBytes,
                    customItems = customRgbaMap,
                    fitMode = "cover",
                )
                val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patchedBytes)
                bundleUpdates[bundleName] = Triple(nh, nc, ns)
                val mb = ModesEngine.ModeBundleRecord(
                    pkg = ModesTables.DEFAULT_PKG,
                    bundleName = bundleName,
                    origFhash = origFhash,
                    origFcrc = origFcrc,
                    origFsize = origFsize,
                    newFhash = nh,
                    newFcrc = nc,
                    newFsize = ns,
                )
                updatedBundleMeta[bundleName] = mb

                // 5) Upsert compatible ActiveModeRecord entries for ModesEngine tracking & single-item restore
                val ts = nowStr()
                for ((item, pngFile) in newlyApplied) {
                    val recId = "style_img::${item.modeCategory}::${item.targetSpriteName}"
                    val labelPrefix = when (item.modeCategory) {
                        "bfx_pettype" -> "属性图标"
                        "emoji" -> "游戏表情"
                        "avatar_frame" -> "头像框"
                        "bfx_headframe" -> "专属战斗头像框"
                        "mintmark_icon" -> "刻印贴图"
                        else -> "批量贴图"
                    }
                    val newRec = ModesEngine.ActiveModeRecord(
                        id = recId,
                        domain = "style",
                        kind = "style_atlas_img",
                        targetKey = item.targetSpriteName,
                        label = "$labelPrefix：${item.targetDisplayName}",
                        detail = "📦 批量导入 (${item.fileName})",
                        paramsJson = JSONObject().apply {
                            put("category", item.modeCategory)
                            put("bundleName", bundleName)
                            put("itemName", item.targetSpriteName)
                            put("pngPath", pngFile.absolutePath)
                        }.toString(),
                        bundles = listOf(mb),
                        timestamp = ts,
                    )
                    activeModes.removeAll { it.kind == newRec.kind && it.targetKey == newRec.targetKey && it.id == newRec.id }
                    activeModes.add(newRec)
                    appliedCount++
                }
            } catch (e: Throwable) {
                failed.add("$bundleName：${e.message ?: e.javaClass.simpleName}")
            }
        }

        if (bundleUpdates.isNotEmpty()) {
            onProgress("正在原子更新 DefaultPackage 清单（${bundleUpdates.size} 个资源包）...")
            skinEngine.commitManifestRebuilt(lm, bundleUpdates = bundleUpdates)

            // Refresh bundle hash references for ALL active records touching these shared bundles
            val refreshed = activeModes.map { rec ->
                if (rec.kind == "style_atlas_img" || rec.kind == "style_namecard_img") {
                    val bn = runCatching { JSONObject(rec.paramsJson).optString("bundleName", "") }.getOrDefault("")
                    val mb = updatedBundleMeta[bn]
                    if (mb != null) {
                        val others = rec.bundles.filterNot { it.bundleName == bn }
                        rec.copy(bundles = others + mb)
                    } else rec
                } else rec
            }
            persistActiveModes(refreshed)
            modesEngine.clearPreviewCache()
        }

        val catLabel = CATEGORIES.firstOrNull { it.id == category }?.shortLabel ?: category
        val summary = buildString {
            append("批量导入「$catLabel」完成：成功写入 $appliedCount 张图")
            if (bundleUpdates.isNotEmpty()) append("（仅合批重编 ${bundleUpdates.size} 个资源包）")
            if (failed.isNotEmpty()) append("，失败 ${failed.size} 项")
            if (appliedCount > 0) append("，重启游戏生效！")
        }
        onProgress(summary)

        BatchApplyResult(
            totalMatched = valid.size,
            appliedCount = appliedCount,
            bundleCount = bundleUpdates.size,
            skippedCount = skipped,
            failedItems = failed,
            summary = summary,
        )
    }

    private data class PristineInfo(
        val bytes: ByteArray,
        val origFhash: String,
        val origFcrc: String,
        val origFsize: Long,
    )

    private fun readPristineBundle(
        bundleRec: YooManifest.BundleRecord,
        activeModes: MutableList<ModesEngine.ActiveModeRecord>,
        log: (String) -> Unit,
    ): PristineInfo {
        val pkg = ModesTables.DEFAULT_PKG
        val existingOrig = activeModes
            .flatMap { it.bundles }
            .firstOrNull { it.pkg == pkg && it.bundleName == bundleRec.name && !it.isVirtual }

        // Detect official weekly update: adopt new official bundle as pristine base if manifest hash drifted
        if (existingOrig != null &&
            !bundleRec.fhash.equals(existingOrig.origFhash, ignoreCase = true) &&
            !bundleRec.fhash.equals(existingOrig.newFhash, ignoreCase = true)
        ) {
            val newBytes = skinEngine.ensureBundleCached(pkg, bundleRec, log)
            val newBak = File(backupRootDir, "$pkg/${bundleRec.fhash.take(2)}/${bundleRec.fhash}/__data")
            newBak.parentFile?.mkdirs()
            if (!newBak.isFile) newBak.writeBytes(newBytes)
            return PristineInfo(newBytes, bundleRec.fhash, bundleRec.fcrc, bundleRec.fsize)
        }

        val origHash = existingOrig?.origFhash ?: bundleRec.fhash
        val origCrc = existingOrig?.origFcrc ?: bundleRec.fcrc
        val origSize = existingOrig?.origFsize ?: bundleRec.fsize
        val bakFile = File(backupRootDir, "$pkg/${origHash.take(2)}/$origHash/__data")
        if (bakFile.isFile) {
            return PristineInfo(bakFile.readBytes(), origHash, origCrc, origSize)
        }
        val bytes = skinEngine.ensureBundleCached(pkg, bundleRec, log)
        if (existingOrig == null) {
            bakFile.parentFile?.mkdirs()
            if (!bakFile.isFile) bakFile.writeBytes(bytes)
        }
        return PristineInfo(bytes, origHash, origCrc, origSize)
    }

    private fun decodeUriBitmap(uri: Uri): Bitmap? {
        return try {
            context.contentResolver.openInputStream(uri)?.use { ins ->
                BitmapFactory.decodeStream(ins)
            }
        } catch (_: Throwable) {
            null
        }
    }

    private fun saveCustomPng(tag: String, bitmap: Bitmap): File {
        val safe = tag.replace(Regex("[^A-Za-z0-9_\\-]"), "_")
        val file = File(customAssetsDir, "$safe.png")
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return file
    }

    private fun bitmapToRgbaImage(bitmap: Bitmap): StyleBundlePatcher.RgbaImage {
        val safe = if (bitmap.config == Bitmap.Config.ARGB_8888 && bitmap.isPremultiplied) {
            bitmap
        } else {
            bitmap.copy(Bitmap.Config.ARGB_8888, false)
        }
        val rgba = ByteArray(safe.width * safe.height * 4)
        safe.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
        UnityFsBundle.unpremultiplyRgbaInPlace(rgba)
        val res = StyleBundlePatcher.RgbaImage(rgba, safe.width, safe.height)
        if (safe !== bitmap) safe.recycle()
        return res
    }

    private fun persistActiveModes(list: List<ModesEngine.ActiveModeRecord>) {
        val arr = JSONArray()
        for (r in list) {
            val bArr = JSONArray()
            for (b in r.bundles) {
                val aArr = JSONArray()
                b.addedAssets.forEach { aArr.put(it) }
                bArr.put(
                    JSONObject().apply {
                        put("pkg", b.pkg)
                        put("bundleName", b.bundleName)
                        put("origFhash", b.origFhash)
                        put("origFcrc", b.origFcrc)
                        put("origFsize", b.origFsize)
                        put("newFhash", b.newFhash)
                        put("newFcrc", b.newFcrc)
                        put("newFsize", b.newFsize)
                        put("isVirtual", b.isVirtual)
                        put("addedAssets", aArr)
                    }
                )
            }
            arr.put(
                JSONObject().apply {
                    put("id", r.id)
                    put("domain", r.domain)
                    put("kind", r.kind)
                    put("targetKey", r.targetKey)
                    put("label", r.label)
                    put("detail", r.detail)
                    put("paramsJson", r.paramsJson)
                    put("bundles", bArr)
                    put("timestamp", r.timestamp)
                }
            )
        }
        val tmp = File(activeModesFile.parentFile, ".active_modes.tmp")
        tmp.writeText(arr.toString(2), Charsets.UTF_8)
        if (!tmp.renameTo(activeModesFile)) {
            tmp.copyTo(activeModesFile, overwrite = true)
            tmp.delete()
        }
    }
}
