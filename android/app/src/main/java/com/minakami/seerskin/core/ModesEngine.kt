package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import android.util.LruCache
import com.minakami.seerskin.storage.StorageBridge
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

/**
 * Full-stack Android engine for Somua (苏摩小屋), AutoCard (群星牌), and LittleHero Studio (小小精灵全能工坊).
 *
 * Uses transactional replay from pristine backups so multiple edits inside shared bundles
 * (portraits, cards, CombatBoard, LittleHero, miniPet, somuamodel, ConfigPackage, video, audio)
 * stack cleanly, undo selectively, and restore byte-for-byte.
 */
class ModesEngine(
    private val context: Context,
    private val bridge: StorageBridge,
    private val skinEngine: AndroidSkinEngine,
) {
    private val lock = Any()
    private val activeModesFile = File(context.filesDir, "active_modes.json")
    private val customAssetsDir = File(context.filesDir, "modes_custom_assets").apply { mkdirs() }
    private val sumoVaultFile = File(context.filesDir, "sumo_diy_vault.json")
    private val lhVideoCacheDir = File(context.cacheDir, "lh_videos").apply { mkdirs() }
    private val thumbDiskCacheDir = File(context.cacheDir, "mode_thumbs_v1").apply { mkdirs() }
    private val previewCache = LruCache<String, Bitmap>(384)

    // Short-lived bundle caches + per-fhash single-flight locks so 10 concurrent cards inside
    // one shared atlas bundle (e.g. somua_portrait / autocard_minipet / cards_0) NEVER pull or LZ4-unpack it 10 times!
    private data class UnpackedTexBundle(
        val fhash: String,
        val unpacked: UnityFsBundle.Bundle,
        val texs: List<UnityFsBundle.Texture2DInfo>,
    )
    private val rawBundleCache = LruCache<String, ByteArray>(6)
    private val unpackedTexCache = LruCache<String, UnpackedTexBundle>(4)
    private val bundleReadLocks = java.util.concurrent.ConcurrentHashMap<String, Any>()

    private fun readBundleBytesCached(pkg: String, bundle: YooManifest.BundleRecord, allowCdnPull: Boolean): ByteArray? {
        val k = "$pkg:${bundle.fhash}"
        rawBundleCache.get(k)?.let { return it }
        val bLock = bundleReadLocks.computeIfAbsent(k) { Any() }
        synchronized(bLock) {
            rawBundleCache.get(k)?.let { return it }
            val bytes = if (allowCdnPull) {
                skinEngine.ensureBundleCached(pkg, bundle)
            } else {
                skinEngine.readBundleBytesOrApk(pkg, bundle.fhash)
            } ?: return null
            if (bytes.size <= 24 * 1024 * 1024) {
                rawBundleCache.put(k, bytes)
            }
            return bytes
        }
    }

    private fun getUnpackedTexBundle(pkg: String, bundle: YooManifest.BundleRecord, allowCdnPull: Boolean): UnpackedTexBundle? {
        val k = "$pkg:${bundle.fhash}"
        unpackedTexCache.get(k)?.let { return it }
        val bLock = bundleReadLocks.computeIfAbsent(k) { Any() }
        synchronized(bLock) {
            unpackedTexCache.get(k)?.let { return it }
            val bytes = readBundleBytesCached(pkg, bundle, allowCdnPull) ?: return null
            val unpacked = UnityFsBundle.unpack(bytes)
            val sf = UnityFsBundle.parseSerializedFile(unpacked.mainSerializedNode().data)
            val texs = UnityFsBundle.listTexture2Ds(sf)
            val entry = UnpackedTexBundle(bundle.fhash, unpacked, texs)
            unpackedTexCache.put(k, entry)
            return entry
        }
    }

    private fun thumbDiskFile(cacheKey: String, fhash: String): File {
        val safe = cacheKey.replace(Regex("[^A-Za-z0-9_.-]"), "_")
        return File(thumbDiskCacheDir, "${safe}_${fhash.take(12)}.png")
    }

    private fun loadDiskThumb(cacheKey: String, fhash: String): Bitmap? {
        val f = thumbDiskFile(cacheKey, fhash)
        if (!f.isFile || f.length() < 32L) return null
        return try {
            BitmapFactory.decodeFile(f.absolutePath)
        } catch (_: Throwable) {
            null
        }
    }

    private fun saveDiskThumb(cacheKey: String, fhash: String, bmp: Bitmap) {
        try {
            val f = thumbDiskFile(cacheKey, fhash)
            val tmp = File(thumbDiskCacheDir, "${f.name}.tmp")
            tmp.outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 90, it) }
            if (!tmp.renameTo(f)) {
                tmp.copyTo(f, overwrite = true)
                tmp.delete()
            }
        } catch (_: Throwable) {
        }
    }

    fun peekModePreviewBitmap(kind: String, itemId: String): Bitmap? =
        previewCache.get("$kind::$itemId")?.takeIf { !it.isRecycled }

    fun peekStylePreviewBitmap(kind: String, itemId: String): Bitmap? =
        previewCache.get("style:$kind:$itemId")?.takeIf { !it.isRecycled }

    // In-memory cache of unpacked somuamodel bundle to keep 70-page lazy texture extraction super fast
    @Volatile
    private var cachedMasterFhash: String = ""
    @Volatile
    private var cachedMasterBundle: UnityFsBundle.Bundle? = null
    @Volatile
    private var cachedMasterMeta: MasterSomuaMeta? = null

    private fun nowStr(): String = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    // ------------------------------------------------------------------
    // Public Data Models
    // ------------------------------------------------------------------
    data class SumoCatalogItem(
        val key: String,
        val name: String,
        val stage: String, // adult | sp | teen | baby | portrait_only
        val stageLabel: String,
        val tag: String,
        val bundleName: String,
        val hasSpine: Boolean,
        val spineCached: Boolean,
        val portraitId: String,
        val hasPortrait: Boolean,
        val portraitCached: Boolean,
        val previewKind: String,
        val previewId: String,
    )

    data class MasterSomuaEntry(
        val id: String,
        val name: String,
        val tag: String,
        val desc: String,
        val partsAvail: Map<String, Boolean>,
        val partPages: Map<String, List<String>>,
        val pages: List<String>,
        val ownPrefix: String,
        val ownPages: List<String>,
        val hasTuanzi: Boolean,
    )

    data class MasterSomuaMeta(
        val fhash: String,
        val skelBytes: ByteArray,
        val atlasText: String,
        val pages: List<String>,
        val somuas: List<MasterSomuaEntry>,
    )

    data class SumoDiyPreset(
        val id: String,
        val name: String,
        val parts: Map<String, String>,
        val note: String = "",
        val createdAt: String = "",
    )

    data class SumoDialoguesSnapshot(
        val actions: List<ModesTables.DangoActionRow>,
        val stories: List<ModesTables.DangoStoryRow>,
        val dangoNames: Map<Int, String>,
        val dangoChoices: List<Pair<Int, String>>,
    )

    data class AutocardSceneItem(
        val id: Int,
        val mapCode: String,
        val name: String,
        val res: String,
        val desc: String,
        val tag: String,
        val isDefault: Boolean,
        val cached: Boolean,
        val previewCached: Boolean,
    )

    data class AutocardPlayerItem(
        val id: String,
        val res: String,
        val name: String,
        val rarity: String,
        val acts: String,
        val desc: String,
        val gain: String,
        val cached: Boolean,
        val uiCached: Boolean,
    )

    data class AutocardCardItem(
        val cardRes: String,
        val numId: Int,
        val name: String,
        val rarity: String,
        val isSkin: Boolean,
        val hasSpine: Boolean,
        val spine: String,
        val baseCardId: String,
        val desc: String,
        val bundleName: String,
        val cached: Boolean,
    )

    data class AutocardRoleItem(
        val id: String,
        val name: String,
        val skillName: String,
        val skillDesc: String,
        val desc: String,
        val spineBundle: String,
        val hasSpine: Boolean,
        val spineCached: Boolean,
        val hasCard: Boolean,
        val cardCached: Boolean,
        val hasHead: Boolean,
        val headCached: Boolean,
    )

    data class AutocardCatalog(
        val scenes: List<AutocardSceneItem>,
        val players: List<AutocardPlayerItem>,
        val cards: List<AutocardCardItem>,
        val roles: List<AutocardRoleItem>,
    )

    data class LhAudioClipItem(
        val id: Int,
        val playerId: String,
        val bundleName: String,
        val voiceKey: String,
        val actualClipName: String,
        val text: String,
        val triggerDesc: String,
        val isEasterEgg: Boolean = false,
        val isReplaced: Boolean = false,
    )

    data class LhVideoItem(
        val clipName: String,
        val label: String,
        val playerId: String,
        val isReplaced: Boolean = false,
    )

    data class LhDossierItem(
        val player: AutocardPlayerItem,
        val hasSpecialActions: Boolean,
        val hasCv: Boolean,
        val cvBundleName: String,
        val videoClipName: String,
        val isLegendShell: Boolean,
    )

    data class LhDossierSnapshot(
        val players: List<LhDossierItem>,
        val videos: List<LhVideoItem>,
        val audioClips: List<LhAudioClipItem>,
    )

    data class SpinePreviewPayload(
        val key: String,
        val title: String,
        val skelBytes: ByteArray,
        val atlasText: String,
        val pageLoader: (String) -> ByteArray?,
        val initialSkins: List<String> = emptyList(),
        val defaultAnim: String = "",
        val defaultExpr: String = "",
        val randomLines: List<String> = emptyList(),
    )

    data class ModeBundleRecord(
        val pkg: String,
        val bundleName: String,
        val origFhash: String,
        val origFcrc: String,
        val origFsize: Long,
        val newFhash: String,
        val newFcrc: String,
        val newFsize: Long,
        val isVirtual: Boolean = false,
        val addedAssets: List<String> = emptyList(),
    )

    data class ActiveModeRecord(
        val id: String,
        val domain: String, // sumo | autocard | littlehero
        val kind: String,
        val targetKey: String,
        val label: String,
        val detail: String,
        val paramsJson: String,
        val bundles: List<ModeBundleRecord>,
        val timestamp: String,
    )

    // ------------------------------------------------------------------
    // ConfigPackage TextAsset Loader & Active Mode Persistence
    // ------------------------------------------------------------------
    private fun loadConfigTextAssets(names: Set<String>): Map<String, ByteArray> {
        val cfgLm = skinEngine.loadManifest(ModesTables.CONFIG_PKG)
        val b = cfgLm.parsed.bundles.firstOrNull() ?: return emptyMap()
        val raw = skinEngine.ensureBundleCached(ModesTables.CONFIG_PKG, b)
        val unpacked = UnityFsBundle.unpack(raw)
        return UnityFsBundle.readAllTextAssets(unpacked, names.map { it.lowercase() }.toSet())
    }

    private fun readPristineBundleBytes(pkg: String, lm: AndroidSkinEngine.LoadedManifest, bundleName: String, log: (String) -> Unit = {}): Pair<YooManifest.BundleRecord, ByteArray> {
        val b = lm.parsed.bundleByName[bundleName]
            ?: throw IllegalStateException("清单 $pkg 中未找到资源包: $bundleName")
        val allRecs = loadActiveModes()
        val existingOrig = allRecs
            .flatMap { it.bundles }
            .firstOrNull { it.pkg == pkg && it.bundleName == bundleName && !it.isVirtual }

        // Weekly official update detection: if manifest's current fhash is NEITHER our old origFhash
        // NOR our patched newFhash, official game updated this bundle -> adopt the NEW official bundle as pristine base!
        if (existingOrig != null &&
            !b.fhash.equals(existingOrig.origFhash, ignoreCase = true) &&
            !b.fhash.equals(existingOrig.newFhash, ignoreCase = true)
        ) {
            log("[周更基底刷新] $pkg/$bundleName 官方原包已更新 (${existingOrig.origFhash.take(8)} → ${b.fhash.take(8)})，采用新版原包重新打补丁")
            val newOrigBytes = skinEngine.ensureBundleCached(pkg, b, log)
            val newBak = File(File(context.filesDir, "backup"), "$pkg/${b.fhash.take(2)}/${b.fhash}/__data")
            newBak.parentFile?.mkdirs()
            if (!newBak.isFile) newBak.writeBytes(newOrigBytes)
            // Refresh orig metadata in active_modes so future restores return to the NEW official bundle
            val refreshed = allRecs.map { r ->
                if (r.bundles.any { it.pkg == pkg && it.bundleName == bundleName && !it.isVirtual }) {
                    r.copy(
                        bundles = r.bundles.map { mb ->
                            if (mb.pkg == pkg && mb.bundleName == bundleName && !mb.isVirtual) {
                                mb.copy(origFhash = b.fhash, origFcrc = b.fcrc, origFsize = b.fsize)
                            } else mb
                        }
                    )
                } else r
            }
            saveActiveModes(refreshed)
            return b to newOrigBytes
        }

        val pristineHash = existingOrig?.origFhash ?: b.fhash
        val bakFile = File(File(context.filesDir, "backup"), "$pkg/${pristineHash.take(2)}/$pristineHash/__data")
        if (bakFile.isFile) {
            return b to bakFile.readBytes()
        }
        // If not backed up yet and bundle is currently original, ensure cached & preserve backup
        if (existingOrig == null) {
            val bytes = skinEngine.ensureBundleCached(pkg, b, log)
            bakFile.parentFile?.mkdirs()
            if (!bakFile.isFile) bakFile.writeBytes(bytes)
            return b to bytes
        }
        // Fallback: try reading current cached bytes
        val curBytes = skinEngine.ensureBundleCached(pkg, b, log)
        return b to curBytes
    }

    fun loadActiveModes(): MutableList<ActiveModeRecord> {
        if (!activeModesFile.isFile) return mutableListOf()
        return try {
            val arr = JSONArray(activeModesFile.readText(Charsets.UTF_8))
            val out = mutableListOf<ActiveModeRecord>()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val bArr = o.optJSONArray("bundles") ?: JSONArray()
                val bundles = ArrayList<ModeBundleRecord>(bArr.length())
                for (j in 0 until bArr.length()) {
                    val bo = bArr.getJSONObject(j)
                    val aArr = bo.optJSONArray("addedAssets") ?: JSONArray()
                    val added = (0 until aArr.length()).map { aArr.getString(it) }
                    bundles.add(
                        ModeBundleRecord(
                            pkg = bo.getString("pkg"),
                            bundleName = bo.getString("bundleName"),
                            origFhash = bo.optString("origFhash", ""),
                            origFcrc = bo.optString("origFcrc", ""),
                            origFsize = bo.optLong("origFsize", 0L),
                            newFhash = bo.optString("newFhash", ""),
                            newFcrc = bo.optString("newFcrc", ""),
                            newFsize = bo.optLong("newFsize", 0L),
                            isVirtual = bo.optBoolean("isVirtual", false),
                            addedAssets = added,
                        )
                    )
                }
                out.add(
                    ActiveModeRecord(
                        id = o.getString("id"),
                        domain = o.getString("domain"),
                        kind = o.getString("kind"),
                        targetKey = o.getString("targetKey"),
                        label = o.getString("label"),
                        detail = o.optString("detail", ""),
                        paramsJson = o.optString("paramsJson", "{}"),
                        bundles = bundles,
                        timestamp = o.optString("timestamp", ""),
                    )
                )
            }
            out
        } catch (_: Throwable) {
            mutableListOf()
        }
    }

    private fun saveActiveModes(list: List<ActiveModeRecord>) {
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
        activeModesFile.writeText(arr.toString(2), Charsets.UTF_8)
    }

    private fun upsertModeRecord(rec: ActiveModeRecord) {
        val list = loadActiveModes()
        list.removeAll { it.kind == rec.kind && it.targetKey == rec.targetKey }
        list.add(rec)
        saveActiveModes(list)
    }

    private fun saveCustomPngFile(tag: String, bitmap: Bitmap): File {
        val safe = tag.replace(Regex("[^A-Za-z0-9_\\-]"), "_")
        val file = File(customAssetsDir, "${safe}.png")
        file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        return file
    }

    // ------------------------------------------------------------------
    // 1. Somua (苏摩小屋) Catalog, Master Rig & Preview Extractors
    // ------------------------------------------------------------------
    fun loadSumoCatalog(): List<SumoCatalogItem> {
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
        val cachedHashes = skinEngine.listAllLocallyAvailableHashes(ModesTables.DEFAULT_PKG)
        val cfgs = loadConfigTextAssets(setOf("dango", "SomuaModelConfig"))
        val dangoRows = cfgs["dango"]?.let { ModesTables.parseDangoBytes(it) } ?: emptyList()
        val somuaRows = cfgs["SomuaModelConfig"]?.let { ModesTables.parseSomuaModelFullBytes(it) } ?: emptyList()
        val dangoByRes = dangoRows.associateBy { it.res }
        val somuaByPid = somuaRows.associateBy { it.petId.toString() }

        val portraitBundle = dm.bundleByName[ModesTables.SOMUA_PORTRAIT_BUNDLE]
        val portraitCached = portraitBundle != null && portraitBundle.fhash in cachedHashes
        val portraitIds = LinkedHashSet<String>()
        if (portraitBundle != null) {
            for ((ap, bid) in dm.assets) {
                if (bid == portraitBundle.index && ap.lowercase().endsWith(".png")) {
                    portraitIds.add(ap.substringAfterLast('/').substringBeforeLast('.'))
                }
            }
        }

        val items = ArrayList<SumoCatalogItem>()
        val seenKeys = HashSet<String>()

        for (b in dm.bundles.sortedBy { it.name }) {
            if (!b.name.startsWith("art_ui_tuanzi_")) continue
            val key = b.name.removePrefix("art_ui_tuanzi_")
            seenKeys.add(key)
            val cached = b.fhash in cachedHashes
            val dRow = dangoByRes[key]

            val name: String
            val stage: String
            val stageLabel: String
            val portraitId: String
            val tag: String
            when {
                key.startsWith("dango_") -> {
                    val pid = key.removePrefix("dango_")
                    val sRow = somuaByPid[pid]
                    name = dRow?.name?.ifBlank { null } ?: sRow?.name?.ifBlank { null } ?: "苏摩 #$pid"
                    stage = "adult"; stageLabel = "成年团子"
                    portraitId = if (pid in portraitIds) pid else ""
                    tag = sRow?.tag ?: ""
                }
                key.startsWith("baby_") -> {
                    val idx = key.removePrefix("baby_")
                    name = ModesTables.BABY_GENE_NAMES[idx] ?: "幼年团子 #$idx"
                    stage = "baby"; stageLabel = "幼年期"; portraitId = ""; tag = "幼年形态"
                }
                key.startsWith("teen_") -> {
                    val idx = key.removePrefix("teen_")
                    name = ModesTables.TEEN_GENE_NAMES[idx] ?: "成长团子 #$idx"
                    stage = "teen"; stageLabel = "成长期"; portraitId = ""; tag = "成长形态"
                }
                else -> {
                    name = dRow?.name?.ifBlank { null } ?: "特殊团子 ($key)"
                    stage = "sp"; stageLabel = "特殊建模"; portraitId = ""; tag = "特殊"
                }
            }
            items.add(
                SumoCatalogItem(
                    key = key, name = name, stage = stage, stageLabel = stageLabel, tag = tag,
                    bundleName = b.name, hasSpine = true, spineCached = cached,
                    portraitId = portraitId, hasPortrait = portraitId.isNotEmpty(),
                    portraitCached = portraitId.isNotEmpty() && portraitCached,
                    previewKind = if (portraitId.isNotEmpty()) "sumo_portrait" else "sumo_spine",
                    previewId = portraitId.ifEmpty { key },
                )
            )
        }

        val sortedPids = portraitIds.sortedWith(compareBy({ it.toIntOrNull() == null }, { it.toIntOrNull() ?: Int.MAX_VALUE }, { it }))
        for (pid in sortedPids) {
            if ("dango_$pid" in seenKeys) continue
            val sRow = somuaByPid[pid]
            items.add(
                SumoCatalogItem(
                    key = "portrait_$pid",
                    name = sRow?.name?.ifBlank { null } ?: "苏摩立绘 #$pid",
                    stage = "portrait_only", stageLabel = "大作战专属",
                    tag = sRow?.tag?.ifBlank { null } ?: "大作战",
                    bundleName = "", hasSpine = false, spineCached = false,
                    portraitId = pid, hasPortrait = true, portraitCached = portraitCached,
                    previewKind = "sumo_portrait", previewId = pid,
                )
            )
        }

        val order = mapOf("adult" to 0, "sp" to 1, "teen" to 2, "baby" to 3, "portrait_only" to 4)
        return items.sortedWith(compareBy({ order[it.stage] ?: 9 }, { it.name }))
    }

    fun loadMasterSomuaMeta(log: (String) -> Unit = {}): MasterSomuaMeta {
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
        val b = dm.bundleByName[ModesTables.SOMUA_MASTER_BUNDLE]
            ?: throw IllegalStateException("DefaultPackage 中未找到苏摩总骨架包 (${ModesTables.SOMUA_MASTER_BUNDLE})")
        if (cachedMasterFhash == b.fhash && cachedMasterMeta != null && cachedMasterBundle != null) {
            return cachedMasterMeta!!
        }
        val raw = skinEngine.ensureBundleCached(ModesTables.DEFAULT_PKG, b, log)
        val unpacked = UnityFsBundle.unpack(raw)
        val texts = UnityFsBundle.readAllTextAssets(unpacked, setOf("somua.skel", "somua.atlas"))
        val skelBytes = texts.entries.firstOrNull { it.key.equals("somua.skel", ignoreCase = true) }?.value
            ?: throw IllegalStateException("somuamodel 缺少 somua.skel")
        val atlasBytes = texts.entries.firstOrNull { it.key.equals("somua.atlas", ignoreCase = true) }?.value
            ?: throw IllegalStateException("somuamodel 缺少 somua.atlas")
        val atlasText = String(atlasBytes, Charsets.UTF_8).replace("\r\n", "\n").replace("\r", "\n")

        val parsed = ModesTables.Spine4BinaryTool.parseSkins(skelBytes)
        val (atlasPages, atlasRegions) = ModesTables.parseSpineAtlasRegions(atlasText)
        val regionToPage = HashMap<String, String>(atlasRegions.size)
        val regionsByPrefix = HashMap<String, MutableList<ModesTables.AtlasRegionInfo>>()
        for (reg in atlasRegions) {
            regionToPage[reg.name] = reg.page
            if (reg.page != "somua.png" && '/' in reg.name) {
                val pref = reg.name.substringBefore('/')
                regionsByPrefix.getOrPut(pref) { ArrayList() }.add(reg)
            }
        }

        val somuaPartsMap = LinkedHashMap<String, MutableMap<String, Pair<Boolean, List<String>>>>()
        for (s in parsed.skins) {
            if ('/' !in s.name) continue
            val sid = s.name.substringBefore('/')
            val part = s.name.substringAfter('/')
            val usedPages = LinkedHashSet<String>()
            for (a in s.attachments) {
                val p = a.path ?: continue
                regionToPage[p]?.let { usedPages.add(it) }
            }
            somuaPartsMap.getOrPut(sid) { LinkedHashMap() }[part] = (s.attachments.isNotEmpty() to usedPages.toList())
        }

        val cfgs = loadConfigTextAssets(setOf("dango", "SomuaModelConfig"))
        val modelByPid = (cfgs["SomuaModelConfig"]?.let { ModesTables.parseSomuaModelFullBytes(it) } ?: emptyList())
            .associateBy { it.petId.toString() }
        val dangoByPid = (cfgs["dango"]?.let { ModesTables.parseDangoBytes(it) } ?: emptyList())
            .associateBy { it.petId.toString() }

        val sortedIds = somuaPartsMap.keys.sortedWith(compareBy({ it.toIntOrNull() == null }, { it.toIntOrNull() ?: Int.MAX_VALUE }, { it }))
        val somuas = ArrayList<MasterSomuaEntry>(sortedIds.size)
        for (sid in sortedIds) {
            val m = modelByPid[sid]
            val d = dangoByPid[sid]
            val name = m?.name?.ifBlank { null } ?: d?.name?.ifBlank { null } ?: "苏摩 #$sid"
            val tag = m?.tag ?: ""
            val desc = m?.desc?.ifBlank { null } ?: d?.desc ?: ""
            val pmap = somuaPartsMap[sid] ?: emptyMap()
            val allPages = LinkedHashSet<String>().apply { add("somua.png") }
            val partsAvail = LinkedHashMap<String, Boolean>()
            val partPages = LinkedHashMap<String, List<String>>()
            for (pk in ModesTables.SOMUA_PART_KEYS) {
                val pi = pmap[pk]
                partsAvail[pk] = pi?.first == true
                val pgs = pi?.second ?: emptyList()
                partPages[pk] = pgs
                allPages.addAll(pgs)
            }
            val pref = when {
                sid in regionsByPrefix -> sid
                ModesTables.MASTER_NON_NUMERIC_PREFIXES[sid] in regionsByPrefix -> ModesTables.MASTER_NON_NUMERIC_PREFIXES[sid]!!
                else -> ""
            }
            val ownPages = (regionsByPrefix[pref] ?: emptyList()).map { it.page }.filter { it != "somua.png" }.distinct()
            val hasTuanzi = (d != null && dm.bundleByName.containsKey("art_ui_tuanzi_${d.res}")) ||
                dm.bundleByName.containsKey("art_ui_tuanzi_dango_$sid")
            somuas.add(MasterSomuaEntry(sid, name, tag, desc, partsAvail, partPages, allPages.toList(), pref, ownPages, hasTuanzi))
        }

        val meta = MasterSomuaMeta(b.fhash, skelBytes, atlasText, atlasPages.map { it.name }, somuas)
        cachedMasterFhash = b.fhash
        cachedMasterBundle = unpacked
        cachedMasterMeta = meta
        return meta
    }

    fun extractMasterSomuaPagePng(pageName: String): ByteArray? {
        val bundle = cachedMasterBundle ?: run {
            loadMasterSomuaMeta()
            cachedMasterBundle
        } ?: return null
        val stem = pageName.substringAfterLast('/').substringBeforeLast('.')
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name.equals(stem, ignoreCase = true) } ?: return null
        val bmp = UnityFsBundle.decodeTexture2D(bundle, tex, premultiplyAlpha = false, maxDim = 2048)
        return try {
            ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
        } finally {
            bmp.recycle()
        }
    }

    fun loadTuanziSpineForPreview(key: String, title: String, log: (String) -> Unit = {}): SpinePreviewPayload {
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
        val bn = "art_ui_tuanzi_$key"
        val b = dm.bundleByName[bn] ?: throw IllegalStateException("未找到团子包: $bn")
        val raw = skinEngine.ensureBundleCached(ModesTables.DEFAULT_PKG, b, log)
        var bundle = UnityFsBundle.unpack(raw)
        var texts = UnityFsBundle.readAllTextAssets(bundle)
        var skelBytes = texts.entries.firstOrNull { it.key.lowercase().endsWith(".skel") }?.value
        var atlasBytes = texts.entries.firstOrNull { it.key.lowercase().endsWith(".atlas") }?.value

        // Handle dango_10 external dependency bundle
        if (skelBytes == null || atlasBytes == null) {
            val depBundle = dm.assetRecords
                .filter { it.bundleId == b.index }
                .flatMap { it.dependIds.toList() }
                .distinct()
                .mapNotNull { dm.bundles.getOrNull(it) }
                .firstOrNull { it.name.contains(key, ignoreCase = true) || it.name.contains("tuanzi", ignoreCase = true) }
            if (depBundle != null) {
                val depRaw = skinEngine.ensureBundleCached(ModesTables.DEFAULT_PKG, depBundle, log)
                bundle = UnityFsBundle.unpack(depRaw)
                texts = UnityFsBundle.readAllTextAssets(bundle)
                skelBytes = texts.entries.firstOrNull { it.key.lowercase().endsWith(".skel") }?.value
                atlasBytes = texts.entries.firstOrNull { it.key.lowercase().endsWith(".atlas") }?.value
            }
        }
        require(skelBytes != null && atlasBytes != null) { "$bn 中未找到 .skel 或 .atlas" }
        val atlasText = String(atlasBytes, Charsets.UTF_8).replace("\r\n", "\n").replace("\r", "\n")
        val finalBundle = bundle
        val sf = UnityFsBundle.parseSerializedFile(finalBundle.mainSerializedNode().data)
        val texList = UnityFsBundle.listTexture2Ds(sf)

        val randomLines = try {
            loadSumoDialogues().actions.map { it.text }.filter { it.isNotBlank() }.distinct().take(40)
        } catch (_: Throwable) {
            emptyList()
        }

        return SpinePreviewPayload(
            key = "tuanzi_$key",
            title = title,
            skelBytes = skelBytes,
            atlasText = atlasText,
            pageLoader = { pageName ->
                val stem = pageName.substringAfterLast('/').substringBeforeLast('.')
                val t = texList.firstOrNull { it.name.equals(stem, ignoreCase = true) } ?: texList.firstOrNull()
                if (t == null) null else {
                    val bmp = UnityFsBundle.decodeTexture2D(finalBundle, t, premultiplyAlpha = false, maxDim = 2048)
                    try {
                        ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
                    } finally {
                        bmp.recycle()
                    }
                }
            },
            defaultAnim = "wait",
            randomLines = randomLines,
        )
    }

    fun loadMasterSomuaForPreview(
        title: String,
        parts: Map<String, String>,
        log: (String) -> Unit = {},
    ): SpinePreviewPayload {
        val meta = loadMasterSomuaMeta(log)
        val skins = ModesTables.SOMUA_PART_KEYS.mapNotNull { pk ->
            val sid = parts[pk]?.trim().orEmpty()
            if (sid.isEmpty()) null else "$sid/$pk"
        }
        val randomLines = try {
            loadSumoDialogues().actions.map { it.text }.filter { it.isNotBlank() }.distinct().take(40)
        } catch (_: Throwable) {
            emptyList()
        }
        return SpinePreviewPayload(
            key = "master_${skins.hashCode()}",
            title = title,
            skelBytes = meta.skelBytes,
            atlasText = meta.atlasText,
            pageLoader = { pageName -> extractMasterSomuaPagePng(pageName) },
            initialSkins = skins,
            defaultAnim = "await",
            defaultExpr = "happy",
            randomLines = randomLines,
        )
    }

    // ------------------------------------------------------------------
    // 2. Sumo Dialogues & DIY Vault
    // ------------------------------------------------------------------
    fun loadSumoDialogues(): SumoDialoguesSnapshot {
        val cfgs = loadConfigTextAssets(setOf("dango", "SomuaModelConfig", "dangoAction", "dangoStory"))
        val dangoRows = cfgs["dango"]?.let { ModesTables.parseDangoBytes(it) } ?: emptyList()
        val modelRows = cfgs["SomuaModelConfig"]?.let { ModesTables.parseSomuaModelFullBytes(it) } ?: emptyList()
        val nameMap = LinkedHashMap<Int, String>()
        for (d in dangoRows) nameMap[d.id] = d.name.ifBlank { "苏摩 #${d.id}" }
        for (m in modelRows) {
            if (m.index > 0 && m.index !in nameMap) nameMap[m.index] = m.name.ifBlank { "苏摩 #${m.index}" }
        }
        val choices = nameMap.entries.sortedBy { it.key }.map { it.key to it.value }
        val actions = cfgs["dangoAction"]?.let { ModesTables.parseDangoActionBytes(it) } ?: emptyList()
        val stories = cfgs["dangoStory"]?.let { ModesTables.parseDangoStoryBytes(it) } ?: emptyList()
        return SumoDialoguesSnapshot(actions, stories, nameMap, choices)
    }

    fun loadSumoDiyVault(): MutableList<SumoDiyPreset> {
        if (!sumoVaultFile.isFile) return mutableListOf()
        return try {
            val arr = JSONArray(sumoVaultFile.readText(Charsets.UTF_8))
            val out = mutableListOf<SumoDiyPreset>()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val pObj = o.optJSONObject("parts") ?: JSONObject()
                val parts = LinkedHashMap<String, String>()
                pObj.keys().forEach { k -> parts[k] = pObj.optString(k, "") }
                out.add(
                    SumoDiyPreset(
                        id = o.optString("id", UUID.randomUUID().toString().take(8)),
                        name = o.optString("name", "未命名混血团子"),
                        parts = parts,
                        note = o.optString("note", ""),
                        createdAt = o.optString("createdAt", ""),
                    )
                )
            }
            out
        } catch (_: Throwable) {
            mutableListOf()
        }
    }

    fun saveSumoDiyPreset(name: String, parts: Map<String, String>, note: String = ""): SumoDiyPreset {
        val list = loadSumoDiyVault()
        val item = SumoDiyPreset(
            id = UUID.randomUUID().toString().take(8),
            name = name.trim().ifEmpty { "混血团子 ${list.size + 1}" },
            parts = parts.filterValues { it.isNotBlank() },
            note = note.trim(),
            createdAt = nowStr(),
        )
        list.add(0, item)
        writeSumoDiyVault(list)
        return item
    }

    fun deleteSumoDiyPreset(id: String) {
        val list = loadSumoDiyVault()
        list.removeAll { it.id == id }
        writeSumoDiyVault(list)
    }

    fun exportSumoDiyShareCode(preset: SumoDiyPreset): String =
        JSONObject().apply {
            put("type", "seerskin_sumo_diy")
            put("name", preset.name)
            put("note", preset.note)
            put("parts", JSONObject(preset.parts))
        }.toString()

    fun importSumoDiyShareCode(rawJson: String): SumoDiyPreset {
        val o = JSONObject(rawJson.trim())
        val pObj = o.optJSONObject("parts") ?: throw IllegalArgumentException("分享码缺少 parts 字段")
        val parts = LinkedHashMap<String, String>()
        for (pk in ModesTables.SOMUA_PART_KEYS) {
            val v = pObj.optString(pk, "").trim()
            if (v.isNotEmpty()) parts[pk] = v
        }
        require(!parts["body"].isNullOrEmpty()) { "分享码缺少身体 (body) 部件" }
        return saveSumoDiyPreset(
            name = o.optString("name", "导入混血团子"),
            parts = parts,
            note = o.optString("note", "由分享码导入"),
        )
    }

    private fun writeSumoDiyVault(list: List<SumoDiyPreset>) {
        val arr = JSONArray()
        for (p in list) {
            arr.put(
                JSONObject().apply {
                    put("id", p.id)
                    put("name", p.name)
                    put("note", p.note)
                    put("createdAt", p.createdAt)
                    put("parts", JSONObject(p.parts))
                }
            )
        }
        sumoVaultFile.writeText(arr.toString(2), Charsets.UTF_8)
    }

    // ------------------------------------------------------------------
    // 3. AutoCard (群星牌) & LittleHero (小小精灵) Catalog + Dossier
    // ------------------------------------------------------------------
    fun loadAutocardCatalog(): AutocardCatalog {
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
        val cachedHashes = skinEngine.listAllLocallyAvailableHashes(ModesTables.DEFAULT_PKG)
        val cfgs = loadConfigTextAssets(
            setOf("autocardScene", "autocardPlayer", "autocardSkin", "autocardRole", "autocardContent")
        )

        val cbBundle = dm.bundleByName[ModesTables.AUTOCARD_COMBATBOARD_BUNDLE]
        val cbCached = cbBundle != null && cbBundle.fhash in cachedHashes
        val bgBundle = dm.bundleByName[ModesTables.AUTOCARD_SCENE_BG_BUNDLE]
        val bgCached = bgBundle != null && bgBundle.fhash in cachedHashes
        val scenes = (cfgs["autocardScene"]?.let { ModesTables.parseAutocardSceneBytes(it) } ?: emptyList()).map {
            AutocardSceneItem(it.id, it.mapCode, it.name, it.res, it.desc, it.tag, it.isDefault, cbCached, bgCached)
        }

        val lhBundle = dm.bundleByName[ModesTables.AUTOCARD_LITTLEHERO_BUNDLE]
        val lhCached = lhBundle != null && lhBundle.fhash in cachedHashes
        val mpBundle = dm.bundleByName[ModesTables.AUTOCARD_MINIPET_BUNDLE]
        val mpCached = mpBundle != null && mpBundle.fhash in cachedHashes
        val lhPrefabs = HashSet<String>()
        if (lhBundle != null) {
            for ((ap, bid) in dm.assets) {
                if (bid == lhBundle.index && ap.lowercase().endsWith(".prefab")) {
                    lhPrefabs.add(ap.substringAfterLast('/').substringBeforeLast('.').lowercase())
                }
            }
        }
        val players = (cfgs["autocardPlayer"]?.let { ModesTables.parseAutocardPlayerBytes(it) } ?: emptyList()).map {
            AutocardPlayerItem(
                id = it.id.toString(), res = it.res, name = it.name, rarity = it.rarity,
                acts = it.acts, desc = it.desc, gain = it.gain,
                cached = lhCached && (it.res.lowercase() in lhPrefabs),
                uiCached = mpCached,
            )
        }

        val skinsRaw = cfgs["autocardSkin"]?.let { ModesTables.parseAutocardSkinBytes(it) } ?: emptyList()
        val contentRaw = cfgs["autocardContent"]?.let { ModesTables.parseAutocardContentBytes(it) } ?: emptyList()
        val skinByRes = skinsRaw.associateBy { it.cardRes.lowercase() }
        val contentByRes = LinkedHashMap<String, ModesTables.AutoCardContentRow>()
        for (c in contentRaw) {
            if (c.cardRes.isNotEmpty() && c.cardRes.lowercase() !in contentByRes) {
                contentByRes[c.cardRes.lowercase()] = c
            }
        }

        val cards = ArrayList<AutocardCardItem>()
        val numRegex = Regex("(\\d+)$")
        for ((ap, bid) in dm.assets) {
            val low = ap.lowercase()
            if (low.startsWith("assets/art/autocard/texture/cards/") && low.endsWith(".png")) {
                val resName = ap.substringAfterLast('/').substringBeforeLast('.')
                val b = dm.bundles[bid]
                val cached = b.fhash in cachedHashes
                val sk = skinByRes[resName.lowercase()]
                val ct = contentByRes[resName.lowercase()]
                val numId = numRegex.find(resName)?.groupValues?.get(1)?.toIntOrNull() ?: 0
                val name = sk?.name ?: ct?.name ?: "卡牌 $resName"
                val rarity = sk?.rarity ?: "普通卡"
                val isSkin = sk != null || (resName.lowercase().startsWith("card_500") && resName.length >= 10)
                val desc = sk?.desc ?: ct?.desc ?: ""
                cards.add(
                    AutocardCardItem(
                        cardRes = resName, numId = numId, name = name, rarity = rarity, isSkin = isSkin,
                        hasSpine = !sk?.spine.isNullOrEmpty(), spine = sk?.spine ?: "",
                        baseCardId = sk?.baseCardId?.toString() ?: "",
                        desc = desc, bundleName = b.name, cached = cached,
                    )
                )
            }
        }
        cards.sortWith(compareBy({ if (it.isSkin) 0 else 1 }, { it.numId }, { it.cardRes }))

        val rolesRaw = cfgs["autocardRole"]?.let { ModesTables.parseAutocardRoleBytes(it) } ?: emptyList()
        val rcBundle = dm.bundleByName[ModesTables.AUTOCARD_ROLE_CARD_BUNDLE]
        val rhBundle = dm.bundleByName[ModesTables.AUTOCARD_ROLE_HEAD_BUNDLE]
        val rcCached = rcBundle != null && rcBundle.fhash in cachedHashes
        val rhCached = rhBundle != null && rhBundle.fhash in cachedHashes
        val roleCardIds = HashSet<String>()
        val roleHeadIds = HashSet<String>()
        val rCardRx = Regex("role_(\\d+)\\.png$", RegexOption.IGNORE_CASE)
        val rHeadRx = Regex("head_(\\d+)\\.png$", RegexOption.IGNORE_CASE)
        if (rcBundle != null) {
            for ((ap, bid) in dm.assets) if (bid == rcBundle.index) rCardRx.find(ap)?.let { roleCardIds.add(it.groupValues[1]) }
        }
        if (rhBundle != null) {
            for ((ap, bid) in dm.assets) if (bid == rhBundle.index) rHeadRx.find(ap)?.let { roleHeadIds.add(it.groupValues[1]) }
        }
        val roles = rolesRaw.map { rl ->
            val rid = rl.id.toString()
            val sbn = ModesTables.roleSpineBundle(rid)
            val sb = dm.bundleByName[sbn]
            AutocardRoleItem(
                id = rid, name = rl.name, skillName = rl.skillName, skillDesc = rl.skillDesc, desc = rl.desc,
                spineBundle = if (sb != null) sbn else "",
                hasSpine = sb != null,
                spineCached = sb != null && sb.fhash in cachedHashes,
                hasCard = rid in roleCardIds, cardCached = (rid in roleCardIds) && rcCached,
                hasHead = rid in roleHeadIds, headCached = (rid in roleHeadIds) && rhCached,
            )
        }.sortedBy { it.id.toIntOrNull() ?: 9999 }

        return AutocardCatalog(scenes, players, cards, roles)
    }

    /**
     * Resolve official autoCardVideo.bytes wrong voice keys (12 known mismatches in #13/#20)
     * plus expose #13 Akexiya's 4 hidden vs-Leiyi Easter-egg voice lines.
     */
    fun loadLittleHeroDossier(existingCatalog: AutocardCatalog? = null): LhDossierSnapshot {
        val cat = existingCatalog ?: loadAutocardCatalog()
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
        val cfgs = loadConfigTextAssets(setOf("autoCardVideo"))
        val videoRows = cfgs["autoCardVideo"]?.let { ModesTables.parseAutocardVideoBytes(it) } ?: emptyList()
        val activeModes = loadActiveModes()
        val replacedClips = activeModes.filter { it.kind == "lh_audio" }.map { it.targetKey.lowercase() }.toSet()
        val replacedVideos = activeModes.filter { it.kind == "lh_video" }.map { it.targetKey.lowercase() }.toSet()

        val dossierPlayers = cat.players.map { pl ->
            val cvBn = ModesTables.cvBundleName(pl.id)
            val hasCv = dm.bundleByName.containsKey(cvBn)
            val vid = ModesTables.LH_VIDEO_BY_PLAYER_ID[pl.id] ?: ""
            val hasSp = pl.acts.split(',').count { it.trim().isNotEmpty() } >= 2
            LhDossierItem(
                player = pl,
                hasSpecialActions = hasSp,
                hasCv = hasCv,
                cvBundleName = if (hasCv) cvBn else "",
                videoClipName = vid,
                isLegendShell = hasSp || vid.isNotEmpty() || pl.rarity.contains("传说") || pl.rarity.contains("史诗"),
            )
        }

        val videos = ModesTables.LH_VIDEO_LABELS.entries.map { (clip, label) ->
            val pid = ModesTables.LH_VIDEO_BY_PLAYER_ID.entries.firstOrNull { it.value == clip }?.key ?: ""
            LhVideoItem(clip, label, pid, isReplaced = clip.lowercase() in replacedVideos)
        }

        // Known official table key -> real AudioClip name fixes for #13 & #20
        val keyFixes = mapOf(
            "voice_match_1" to "voice_startMatch_1",
            "voice_match_2" to "voice_startMatch_2",
            "voice_scene" to "voice_enterScene",
            "voice_gamestart_1" to "voice_startGame_1",
            "voice_gamestart_2" to "voice_startGame_2",
            "voice_battleround_1" to "voice_battleRound_1",
        )

        val audioClips = ArrayList<LhAudioClipItem>(videoRows.size + 16)
        for (row in videoRows) {
            val pid = row.playerId.toString()
            val bn = ModesTables.cvBundleName(pid)
            val fixedClip = if (pid == "13" || pid == "20") {
                keyFixes[row.voiceKey.lowercase()] ?: row.voiceKey
            } else {
                row.voiceKey
            }
            audioClips.add(
                LhAudioClipItem(
                    id = row.id,
                    playerId = pid,
                    bundleName = bn,
                    voiceKey = row.voiceKey,
                    actualClipName = fixedClip,
                    text = row.text,
                    triggerDesc = row.triggerDesc,
                    isReplaced = "${bn}:${fixedClip}".lowercase() in replacedClips,
                )
            )
        }
        // Add Akexiya (#13) 4 hidden vs-Leiyi Easter-egg clips
        val easterEggs = listOf(
            Triple("voice_battleRound_leiyi", "对阵雷伊 · 回合开始（隐藏彩蛋）", "极度冰凌·阿克希亚专属隐藏语音"),
            Triple("voice_battleWin_leiyi", "对阵雷伊 · 回合胜利（隐藏彩蛋）", "极度冰凌·阿克希亚专属隐藏语音"),
            Triple("voice_battleDraw_leiyi", "对阵雷伊 · 回合平局（隐藏彩蛋）", "极度冰凌·阿克希亚专属隐藏语音"),
            Triple("voice_battleLose_leiyi", "对阵雷伊 · 回合落败（隐藏彩蛋）", "极度冰凌·阿克希亚专属隐藏语音"),
        )
        val akBn = ModesTables.cvBundleName("13")
        easterEggs.forEachIndexed { i, (clip, trig, txt) ->
            audioClips.add(
                LhAudioClipItem(
                    id = 9001 + i, playerId = "13", bundleName = akBn,
                    voiceKey = clip, actualClipName = clip, text = txt, triggerDesc = trig,
                    isEasterEgg = true, isReplaced = "${akBn}:${clip}".lowercase() in replacedClips,
                )
            )
        }

        return LhDossierSnapshot(dossierPlayers, videos, audioClips)
    }

    fun loadCharacterSpineForPreview(
        kind: String, // "player" | "role"
        key: String,
        title: String,
        log: (String) -> Unit = {},
    ): SpinePreviewPayload {
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
        val bn = if (kind == "role") ModesTables.roleSpineBundle(key) else ModesTables.spineCharShareBundle(key)
        val b = dm.bundleByName[bn] ?: throw IllegalStateException("未找到 Spine 包: $bn")
        val raw = skinEngine.ensureBundleCached(ModesTables.DEFAULT_PKG, b, log)
        val bundle = UnityFsBundle.unpack(raw)
        val texts = UnityFsBundle.readAllTextAssets(bundle)
        val skelBytes = texts.entries.firstOrNull { it.key.lowercase().endsWith(".skel") }?.value
            ?: throw IllegalStateException("$bn 缺少 .skel")
        val atlasBytes = texts.entries.firstOrNull { it.key.lowercase().endsWith(".atlas") }?.value
            ?: throw IllegalStateException("$bn 缺少 .atlas")
        val atlasText = String(atlasBytes, Charsets.UTF_8).replace("\r\n", "\n").replace("\r", "\n")
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val texList = UnityFsBundle.listTexture2Ds(sf)

        return SpinePreviewPayload(
            key = "${kind}_$key",
            title = title,
            skelBytes = skelBytes,
            atlasText = atlasText,
            pageLoader = { pageName ->
                val stem = pageName.substringAfterLast('/').substringBeforeLast('.')
                val t = texList.firstOrNull { it.name.equals(stem, ignoreCase = true) } ?: texList.firstOrNull()
                if (t == null) null else {
                    val bmp = UnityFsBundle.decodeTexture2D(bundle, t, premultiplyAlpha = false, maxDim = 2048)
                    try {
                        ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }.toByteArray()
                    } finally {
                        bmp.recycle()
                    }
                }
            },
            defaultAnim = if (kind == "role") "idle" else "stay",
            randomLines = listOf("群星闪耀！", "这把稳了！", "看我操作！", "下次一定！", "贴贴~"),
        )
    }

    // ------------------------------------------------------------------
    // 4. Preview Bitmap Extractor (3-Tier Cache: RAM LRU -> Disk PNG by fhash -> Shared Unpacked Bundle)
    // ------------------------------------------------------------------
    fun getModePreviewBitmap(kind: String, itemId: String, allowCdnPull: Boolean = true): Bitmap? {
        val ck = "$kind::$itemId"
        previewCache.get(ck)?.takeIf { !it.isRecycled }?.let { return it }
        return try {
            val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
            val (bundle, texName, maxDim) = when (kind) {
                "sumo_portrait" -> Triple(dm.bundleByName[ModesTables.SOMUA_PORTRAIT_BUNDLE], itemId, 280)
                "sumo_spine" -> Triple(dm.bundleByName["art_ui_tuanzi_$itemId"], null, 256)
                "ac_scene" -> Triple(dm.bundleByName[ModesTables.AUTOCARD_SCENE_BG_BUNDLE], itemId, 480)
                "ac_player", "ac_player_head" -> Triple(dm.bundleByName[ModesTables.AUTOCARD_MINIPET_BUNDLE], "minpet_collection_$itemId", 240)
                "ac_player_art" -> Triple(dm.bundleByName[ModesTables.AUTOCARD_MINIPET_BUNDLE], "miniPet_$itemId", 420)
                "ac_player_bg" -> Triple(dm.bundleByName[ModesTables.AUTOCARD_MINIPET_BUNDLE], "miniPet_Bg_$itemId", 420)
                "ac_player_item" -> Triple(dm.bundleByName[ModesTables.AUTOCARD_MINIPET_BUNDLE], "minPet_item_$itemId", 220)
                "ac_card" -> Triple(dm.findAsset(ModesTables.cardAssetPath(itemId))?.second, itemId, 280)
                "ac_role_head" -> Triple(dm.bundleByName[ModesTables.AUTOCARD_ROLE_HEAD_BUNDLE], "head_$itemId", 180)
                "ac_role_card" -> Triple(dm.bundleByName[ModesTables.AUTOCARD_ROLE_CARD_BUNDLE], "role_$itemId", 280)
                else -> Triple(null, null, 256)
            }
            if (bundle == null) return null

            // Tier 2: Disk cache keyed by exact bundle fhash (auto-invalidates on skin swap or weekly update!)
            loadDiskThumb(ck, bundle.fhash)?.let { diskBmp ->
                previewCache.put(ck, diskBmp)
                return diskBmp
            }

            // Tier 3: Shared unpacked bundle cache (10 cards in same atlas bundle only unpack ONCE!)
            val uEntry = getUnpackedTexBundle(ModesTables.DEFAULT_PKG, bundle, allowCdnPull) ?: return null
            val targetTex = if (texName != null) {
                uEntry.texs.firstOrNull { it.name.equals(texName, ignoreCase = true) }
                    ?: if (kind == "ac_player" || kind == "ac_player_head") {
                        uEntry.texs.firstOrNull { it.name.equals("miniPet_$itemId", ignoreCase = true) }
                    } else null
            } else {
                uEntry.texs.firstOrNull()
            } ?: return null

            val bmp = UnityFsBundle.decodeTexture2D(uEntry.unpacked, targetTex, premultiplyAlpha = true, maxDim = maxDim)
            previewCache.put(ck, bmp)
            saveDiskThumb(ck, bundle.fhash, bmp)
            bmp
        } catch (_: Throwable) {
            null
        }
    }

    fun clearPreviewCache() {
        previewCache.evictAll()
        rawBundleCache.evictAll()
        unpackedTexCache.evictAll()
    }

    // ------------------------------------------------------------------
    // 5. LittleHero Video Playback & Replacement
    // ------------------------------------------------------------------
    fun extractAutocardVideoFile(clipName: String, log: (String) -> Unit = {}): File {
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed
        val b = dm.bundleByName[ModesTables.AUTOCARD_VIDEO_BUNDLE]
            ?: throw IllegalStateException("未找到群星牌视频包 (${ModesTables.AUTOCARD_VIDEO_BUNDLE})")
        val outFile = File(lhVideoCacheDir, "${clipName}_${b.fhash.take(10)}.mp4")
        if (outFile.isFile && outFile.length() > 1024) return outFile
        val raw = skinEngine.ensureBundleCached(ModesTables.DEFAULT_PKG, b, log)
        val unpacked = UnityFsBundle.unpack(raw)
        val sf = UnityFsBundle.parseSerializedFile(unpacked.mainSerializedNode().data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(unpacked.mainSerializedNode().data)
        val resNode = unpacked.findNodeBySuffix(".resource")
            ?: throw IllegalStateException("视频包内缺少 .resource")
        for (obj in sf.objects) {
            if (obj.classId != 329) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val nm = tt["m_Name"]?.toString() ?: ""
            if (nm.equals(clipName, ignoreCase = true)) {
                @Suppress("UNCHECKED_CAST")
                val er = tt["m_ExternalResources"] as? Map<String, Any?> ?: continue
                val off = (er["m_Offset"] as? Number)?.toLong() ?: 0L
                val sz = (er["m_Size"] as? Number)?.toLong() ?: 0L
                val mp4 = resNode.data.copyOfRange(off.toInt(), (off + sz).toInt())
                outFile.writeBytes(mp4)
                return outFile
            }
        }
        throw IllegalStateException("视频包中未找到视频: $clipName")
    }

    fun replaceAutocardVideo(clipName: String, mp4Bytes: ByteArray, log: (String) -> Unit = {}): String = synchronized(lock) {
        require(mp4Bytes.size > 1024) { "所选 MP4 文件过小或无效" }
        val saved = File(customAssetsDir, "lh_vid_${clipName}.mp4").apply { writeBytes(mp4Bytes) }
        val params = JSONObject().apply {
            put("clipName", clipName)
            put("mp4Path", saved.absolutePath)
        }
        val label = ModesTables.LH_VIDEO_LABELS[clipName] ?: clipName
        val rec = ActiveModeRecord(
            id = "lh_video::$clipName",
            domain = "littlehero",
            kind = "lh_video",
            targetKey = clipName,
            label = "大招视频：$label",
            detail = "自定义 MP4 (${mp4Bytes.size / 1024} KB)",
            paramsJson = params.toString(),
            bundles = emptyList(),
            timestamp = nowStr(),
        )
        upsertModeRecord(rec)
        reconcileAutocardVideoBundle(log)
        "已替换群星牌视频：$label"
    }

    @Suppress("UNCHECKED_CAST")
    private fun reconcileAutocardVideoBundle(log: (String) -> Unit) {
        val list = loadActiveModes()
        val vidRecs = list.filter { it.kind == "lh_video" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val b = lm.parsed.bundleByName[ModesTables.AUTOCARD_VIDEO_BUNDLE] ?: return
        val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.bundleName == ModesTables.AUTOCARD_VIDEO_BUNDLE }

        if (vidRecs.isEmpty()) {
            if (existingOrig != null) {
                skinEngine.commitManifestRebuilt(
                    lm,
                    bundleUpdates = mapOf(b.name to Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)),
                )
            }
            return
        }

        val (_, pristineBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, b.name, log)
        val origFhash = existingOrig?.origFhash ?: b.fhash
        val origFcrc = existingOrig?.origFcrc ?: b.fcrc
        val origFsize = existingOrig?.origFsize ?: b.fsize

        val overrides = LinkedHashMap<String, ByteArray>()
        for (r in vidRecs) {
            val p = JSONObject(r.paramsJson)
            val f = File(p.optString("mp4Path", ""))
            if (f.isFile) overrides[r.targetKey.lowercase()] = f.readBytes()
        }

        val bundle = UnityFsBundle.unpack(pristineBytes)
        val mainNode = bundle.mainSerializedNode()
        val sf = UnityFsBundle.parseSerializedFile(mainNode.data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(mainNode.data)
        val resNode = bundle.findNodeBySuffix(".resource")
            ?: throw IllegalStateException("视频包缺少 .resource")
        val oldRes = resNode.data
        val newRes = ByteArrayOutputStream(oldRes.size + 65536)
        val reps = LinkedHashMap<Long, ByteArray>()

        for (obj in sf.objects) {
            if (obj.classId != 329) continue
            val root = types.getOrNull(obj.typeId)?.rootNode ?: continue
            val tt = UnityTypeTree.readObject(root, sf.objectBytes(obj))
            val nm = tt["m_Name"]?.toString() ?: ""
            val er = (tt["m_ExternalResources"] as? MutableMap<String, Any?>) ?: continue
            val curOff = (er["m_Offset"] as? Number)?.toLong() ?: 0L
            val curSz = (er["m_Size"] as? Number)?.toLong() ?: 0L
            val newOff = newRes.size().toLong()
            val ov = overrides[nm.lowercase()]
            if (ov != null) {
                val fastMp4 = try { Mp4SpeedPatcher.fastStartMp4(ov) } catch (_: Throwable) { ov }
                newRes.write(fastMp4)
                er["m_Offset"] = newOff
                er["m_Size"] = fastMp4.size.toLong()
                reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            } else {
                newRes.write(oldRes, curOff.toInt(), curSz.toInt())
                er["m_Offset"] = newOff
                er["m_Size"] = curSz
                reps[obj.pathId] = UnityTypeTree.writeObject(root, tt)
            }
        }
        resNode.data = newRes.toByteArray()
        mainNode.data = UnityFsBundle.rebuildSerializedFile(sf, reps)
        val patched = UnityFsBundle.pack(bundle)
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(b.name to Triple(nh, nc, ns)))

        val mb = ModeBundleRecord(ModesTables.DEFAULT_PKG, b.name, origFhash, origFcrc, origFsize, nh, nc, ns)
        val updated = list.map { if (it.kind == "lh_video") it.copy(bundles = listOf(mb)) else it }
        saveActiveModes(updated)
        log("[小小精灵影院] 已写入 ${overrides.size} 支自定义大招视频")
    }

    // ------------------------------------------------------------------
    // 6. Audio Decode (Any Android Audio -> PCM16 FSB5) & Replacement
    // ------------------------------------------------------------------
    fun decodeUriToPcm16Fsb5(uri: Uri): Pair<ByteArray, Triple<Int, Int, Float>> {
        val tmp = File(context.cacheDir, "audio_import_${System.currentTimeMillis()}.tmp")
        try {
            context.contentResolver.openInputStream(uri)?.use { ins ->
                tmp.outputStream().use { ins.copyTo(it) }
            } ?: throw IllegalStateException("无法读取所选音频文件")
            val (pcm, ch, sr) = decodeAudioFileToPcm16(tmp)
            val supported = setOf(8000, 11000, 11025, 16000, 22050, 24000, 32000, 44100, 48000)
            val targetSr = if (sr in supported) sr else if (sr > 44100) 48000 else 44100
            val finalPcm = if (targetSr != sr) resamplePcm16(pcm, ch, sr, targetSr) else pcm
            val dur = (finalPcm.size / (2 * ch)).toFloat() / targetSr.toFloat()
            val fsb5 = UnityFsBundle.buildPcm16Fsb5(finalPcm, targetSr, ch)
            return fsb5 to Triple(ch, targetSr, dur)
        } finally {
            tmp.delete()
        }
    }

    private fun decodeAudioFileToPcm16(file: File): Triple<ByteArray, Int, Int> {
        val extractor = MediaExtractor()
        extractor.setDataSource(file.absolutePath)
        var trackIdx = -1
        var format: MediaFormat? = null
        for (i in 0 until extractor.trackCount) {
            val f = extractor.getTrackFormat(i)
            val mime = f.getString(MediaFormat.KEY_MIME) ?: ""
            if (mime.startsWith("audio/")) {
                trackIdx = i; format = f; break
            }
        }
        require(trackIdx >= 0 && format != null) { "所选文件中未找到有效音轨" }
        extractor.selectTrack(trackIdx)
        val mime = format.getString(MediaFormat.KEY_MIME)!!
        var channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
        var sampleRate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE)

        val codec = MediaCodec.createDecoderByType(mime)
        codec.configure(format, null, null, 0)
        codec.start()
        val outPcm = ByteArrayOutputStream(131072)
        val info = MediaCodec.BufferInfo()
        var inputDone = false
        var outputDone = false
        try {
            while (!outputDone) {
                if (!inputDone) {
                    val inIdx = codec.dequeueInputBuffer(10_000)
                    if (inIdx >= 0) {
                        val ib = codec.getInputBuffer(inIdx)!!
                        val sz = extractor.readSampleData(ib, 0)
                        if (sz < 0) {
                            codec.queueInputBuffer(inIdx, 0, 0, 0L, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            codec.queueInputBuffer(inIdx, 0, sz, extractor.sampleTime, 0)
                            extractor.advance()
                        }
                    }
                }
                val outIdx = codec.dequeueOutputBuffer(info, 10_000)
                when {
                    outIdx >= 0 -> {
                        val ob = codec.getOutputBuffer(outIdx)!!
                        if (info.size > 0) {
                            val chunk = ByteArray(info.size)
                            ob.position(info.offset)
                            ob.get(chunk)
                            outPcm.write(chunk)
                        }
                        codec.releaseOutputBuffer(outIdx, false)
                        if ((info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) outputDone = true
                    }
                    outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        val nf = codec.outputFormat
                        if (nf.containsKey(MediaFormat.KEY_CHANNEL_COUNT)) channels = nf.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                        if (nf.containsKey(MediaFormat.KEY_SAMPLE_RATE)) sampleRate = nf.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                    }
                }
            }
        } finally {
            codec.stop(); codec.release(); extractor.release()
        }
        val rawPcm = outPcm.toByteArray()
        require(rawPcm.size >= 4) { "解码音频为空" }
        // Collapse >2 channels to stereo
        val finalCh = minOf(2, maxOf(1, channels))
        val pcm2 = if (channels > 2) {
            val frames = rawPcm.size / (2 * channels)
            val collapsed = ByteArray(frames * 4)
            for (f in 0 until frames) {
                System.arraycopy(rawPcm, f * channels * 2, collapsed, f * 4, 4)
            }
            collapsed
        } else rawPcm
        return Triple(pcm2, finalCh, sampleRate)
    }

    private fun resamplePcm16(pcm: ByteArray, ch: Int, srcSr: Int, dstSr: Int): ByteArray {
        val inFrames = pcm.size / (2 * ch)
        val outFrames = maxOf(1, ((inFrames.toLong() * dstSr) / srcSr).toInt())
        val inBb = ByteBuffer.wrap(pcm).order(ByteOrder.LITTLE_ENDIAN)
        val out = ByteArray(outFrames * 2 * ch)
        val outBb = ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN)
        for (of in 0 until outFrames) {
            val pos = if (outFrames > 1) of.toDouble() * (inFrames - 1) / (outFrames - 1) else 0.0
            val i0 = pos.toInt().coerceIn(0, inFrames - 1)
            val i1 = (i0 + 1).coerceAtMost(inFrames - 1)
            val frac = pos - i0
            for (c in 0 until ch) {
                val s0 = inBb.getShort((i0 * ch + c) * 2).toInt()
                val s1 = inBb.getShort((i1 * ch + c) * 2).toInt()
                val v = (s0 * (1.0 - frac) + s1 * frac).toInt().coerceIn(-32768, 32767)
                outBb.putShort((of * ch + c) * 2, v.toShort())
            }
        }
        return out
    }

    fun replaceLittleHeroAudio(
        bundleName: String,
        clipName: String,
        uri: Uri,
        label: String,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val (fsb5, meta) = decodeUriToPcm16Fsb5(uri)
        val key = "$bundleName:$clipName"
        val safe = key.replace(Regex("[^A-Za-z0-9_\\-]"), "_")
        val fsbFile = File(customAssetsDir, "lh_aud_${safe}.fsb5").apply { writeBytes(fsb5) }
        val params = JSONObject().apply {
            put("bundleName", bundleName)
            put("clipName", clipName)
            put("fsbPath", fsbFile.absolutePath)
            put("channels", meta.first)
            put("sampleRate", meta.second)
            put("duration", meta.third.toDouble())
        }
        upsertModeRecord(
            ActiveModeRecord(
                id = "lh_audio::$key",
                domain = "littlehero",
                kind = "lh_audio",
                targetKey = key,
                label = "语音替换：$label",
                detail = "${clipName} (${"%.1f".format(meta.third)}s PCM16)",
                paramsJson = params.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileAudioBundle(bundleName, log)
        "已替换语音：$label（${"%.1f".format(meta.third)}秒）"
    }

    private fun reconcileAudioBundle(bundleName: String, log: (String) -> Unit) {
        val list = loadActiveModes()
        val recs = list.filter { it.kind == "lh_audio" && JSONObject(it.paramsJson).optString("bundleName") == bundleName }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val b = lm.parsed.bundleByName[bundleName] ?: return
        val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.bundleName == bundleName && !it.isVirtual }

        if (recs.isEmpty()) {
            if (existingOrig != null) {
                skinEngine.commitManifestRebuilt(
                    lm,
                    bundleUpdates = mapOf(b.name to Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)),
                )
            }
            return
        }

        val (_, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bundleName, log)
        val origFhash = existingOrig?.origFhash ?: b.fhash
        val origFcrc = existingOrig?.origFcrc ?: b.fcrc
        val origFsize = existingOrig?.origFsize ?: b.fsize

        val overrides = LinkedHashMap<String, Pair<ByteArray, Triple<Int, Int, Float>>>()
        for (r in recs) {
            val p = JSONObject(r.paramsJson)
            val f = File(p.optString("fsbPath", ""))
            if (f.isFile) {
                overrides[p.getString("clipName")] = f.readBytes() to Triple(
                    p.optInt("channels", 1),
                    p.optInt("sampleRate", 48000),
                    p.optDouble("duration", 1.0).toFloat(),
                )
            }
        }
        val patched = UnityFsBundle.patchAudioClipsInBundle(pristine, overrides)
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(b.name to Triple(nh, nc, ns)))

        val mb = ModeBundleRecord(ModesTables.DEFAULT_PKG, b.name, origFhash, origFcrc, origFsize, nh, nc, ns)
        val updated = list.map {
            if (it.kind == "lh_audio" && JSONObject(it.paramsJson).optString("bundleName") == bundleName) {
                it.copy(bundles = listOf(mb))
            } else it
        }
        saveActiveModes(updated)
        log("[试音室] 已更新语音包 $bundleName（含 ${overrides.size} 条自定义语音）")
    }

    // ------------------------------------------------------------------
    // 7. Somua Operations (Tuanzi Swap, Portrait Inject, 9-Part DIY, Dialogues)
    // ------------------------------------------------------------------
    fun swapSumoTuanzi(
        targetKey: String,
        sourceKey: String,
        targetName: String,
        sourceName: String,
        syncPortrait: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        require(targetKey != sourceKey) { "目标与来源苏摩不能相同" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val tBn = "art_ui_tuanzi_$targetKey"
        val sBn = "art_ui_tuanzi_$sourceKey"
        val tB = lm.parsed.bundleByName[tBn] ?: throw IllegalStateException("未找到目标团子包: $tBn")
        val sB = lm.parsed.bundleByName[sBn] ?: throw IllegalStateException("未找到来源团子包: $sBn")

        val (_, tOrigBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, tBn, log)
        val (_, sOrigBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, sBn, log)

        val tAssets = lm.parsed.assetRecords.filter { it.bundleId == tB.index }
        val sAssets = lm.parsed.assetRecords.filter { it.bundleId == sB.index }
        val tAtlasPath = tAssets.firstOrNull { it.assetPath.lowercase().endsWith("_atlas.asset") }?.assetPath
            ?: throw IllegalStateException("目标团子包缺少 _atlas.asset")
        val tSkelPath = tAssets.firstOrNull { it.assetPath.lowercase().endsWith("_skeletondata.asset") }?.assetPath
            ?: throw IllegalStateException("目标团子包缺少 _skeletondata.asset")

        val retargeted = UnityFsBundle.retargetSpineBundleBytes(sOrigBytes, tBn, tAtlasPath, tSkelPath)
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, retargeted)

        // Sync depend_ids (critical for dango_10 external dependency!)
        val sDeps = sAssets.flatMap { it.dependIds.toList() }.distinct().toIntArray()
        val depUpds = tAssets.associate { it.assetPath to sDeps }
        skinEngine.commitManifestRebuilt(
            lm,
            bundleUpdates = mapOf(tBn to Triple(nh, nc, ns)),
            assetDependUpdates = depUpds,
        )

        val existingOrig = loadActiveModes().flatMap { it.bundles }.firstOrNull { it.bundleName == tBn }
        val mb = ModeBundleRecord(
            ModesTables.DEFAULT_PKG, tBn,
            existingOrig?.origFhash ?: tB.fhash,
            existingOrig?.origFcrc ?: tB.fcrc,
            existingOrig?.origFsize ?: tB.fsize,
            nh, nc, ns,
        )
        upsertModeRecord(
            ActiveModeRecord(
                id = "sumo_tuanzi::$targetKey",
                domain = "sumo",
                kind = "sumo_tuanzi",
                targetKey = targetKey,
                label = "苏摩换肤：$targetName",
                detail = "→ $sourceName" + if (syncPortrait) "（含立绘）" else "",
                paramsJson = JSONObject().apply {
                    put("targetKey", targetKey); put("sourceKey", sourceKey)
                    put("syncPortrait", syncPortrait)
                }.toString(),
                bundles = listOf(mb),
                timestamp = nowStr(),
            )
        )

        if (syncPortrait && targetKey.startsWith("dango_") && sourceKey.startsWith("dango_")) {
            val tPid = targetKey.removePrefix("dango_")
            val sPid = sourceKey.removePrefix("dango_")
            try {
                swapSumoPortraitInternal(tPid, sPid, targetName, sourceName, log)
            } catch (_: Throwable) {
                // Target or source may not have battle portrait; harmless
            }
        }
        clearPreviewCache()
        log("[苏摩换肤] $targetName → $sourceName 完成")
        "已将苏摩「$targetName」替换为「$sourceName」"
    }

    private fun swapSumoPortraitInternal(tPid: String, sPid: String, targetName: String, sourceName: String, log: (String) -> Unit) {
        upsertModeRecord(
            ActiveModeRecord(
                id = "sumo_portrait::$tPid",
                domain = "sumo",
                kind = "sumo_portrait",
                targetKey = tPid,
                label = "苏摩立绘：$targetName",
                detail = "→ $sourceName 立绘",
                paramsJson = JSONObject().apply {
                    put("mode", "swap"); put("sourcePid", sPid)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileSumoPortraitBundle(log)
    }

    fun injectSumoPortrait(portraitId: String, name: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        val f = saveCustomPngFile("sumo_portrait_$portraitId", bitmap)
        upsertModeRecord(
            ActiveModeRecord(
                id = "sumo_portrait::$portraitId",
                domain = "sumo",
                kind = "sumo_portrait",
                targetKey = portraitId,
                label = "苏摩自定义立绘：$name",
                detail = "512×407 自定义图片",
                paramsJson = JSONObject().apply {
                    put("mode", "custom"); put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileSumoPortraitBundle(log)
        clearPreviewCache()
        "已将「$name」大作战立绘替换为自定义图片"
    }

    private fun reconcileSumoPortraitBundle(log: (String) -> Unit) {
        val list = loadActiveModes()
        val recs = list.filter { it.kind == "sumo_portrait" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val b = lm.parsed.bundleByName[ModesTables.SOMUA_PORTRAIT_BUNDLE] ?: return
        val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.bundleName == b.name }

        if (recs.isEmpty()) {
            if (existingOrig != null) {
                skinEngine.commitManifestRebuilt(
                    lm,
                    bundleUpdates = mapOf(b.name to Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)),
                )
            }
            return
        }

        val (_, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, b.name, log)
        val origFhash = existingOrig?.origFhash ?: b.fhash
        val origFcrc = existingOrig?.origFcrc ?: b.fcrc
        val origFsize = existingOrig?.origFsize ?: b.fsize

        val pristineUnpacked = UnityFsBundle.unpack(pristine)
        val rawSwaps = LinkedHashMap<String, UnityFsBundle.RawTextureEntry>()
        val customs = LinkedHashMap<String, UnityFsBundle.CustomTextureSpec>()
        val toRecycle = ArrayList<Bitmap>()
        try {
            for (r in recs) {
                val p = JSONObject(r.paramsJson)
                if (p.optString("mode") == "swap") {
                    val sPid = p.getString("sourcePid")
                    rawSwaps[r.targetKey] = UnityFsBundle.extractTextureRawEntry(pristineUnpacked, sPid)
                } else {
                    val f = File(p.optString("pngPath", ""))
                    if (f.isFile) {
                        val bmp = BitmapFactory.decodeFile(f.absolutePath) ?: continue
                        toRecycle.add(bmp)
                        customs[r.targetKey] = UnityFsBundle.CustomTextureSpec(bmp, 512, 407, fitMode = "contain")
                    }
                }
            }
            val patched = UnityFsBundle.patchTexturesInBundle(pristine, rawSwaps, customs)
            val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
            skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(b.name to Triple(nh, nc, ns)))
            val mb = ModeBundleRecord(ModesTables.DEFAULT_PKG, b.name, origFhash, origFcrc, origFsize, nh, nc, ns)
            saveActiveModes(list.map { if (it.kind == "sumo_portrait") it.copy(bundles = listOf(mb)) else it })
            log("[苏摩立绘] 已写入 ${rawSwaps.size + customs.size} 张立绘")
        } finally {
            toRecycle.forEach { it.recycle() }
        }
    }

    fun applySumoDiy(
        targetId: String,
        targetName: String,
        parts: Map<String, String>,
        customPortraitBmp: Bitmap? = null,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val cleanParts = parts.filterValues { it.isNotBlank() }
        require(!cleanParts["body"].isNullOrEmpty()) { "请至少选择一个「身体」部件" }
        val summary = ModesTables.SOMUA_PARTS.mapNotNull { (k, lbl) ->
            cleanParts[k]?.let { "$lbl:#$it" }
        }.take(4).joinToString(" · ")
        upsertModeRecord(
            ActiveModeRecord(
                id = "sumo_diy::$targetId",
                domain = "sumo",
                kind = "sumo_diy",
                targetKey = targetId,
                label = "捏团子DIY：$targetName (#$targetId)",
                detail = summary,
                paramsJson = JSONObject().apply {
                    put("targetId", targetId)
                    put("parts", JSONObject(cleanParts))
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileSumoMasterAndConfig(log)
        if (customPortraitBmp != null) {
            try {
                injectSumoPortrait(targetId, "$targetName(DIY)", customPortraitBmp, log)
            } catch (_: Throwable) {
            }
        }
        cachedMasterFhash = ""
        cachedMasterBundle = null
        cachedMasterMeta = null
        "已将 9 部件混血 DIY 写入苏摩「$targetName (#$targetId)」！（请大退重启游戏生效）"
    }

    fun saveSumoDialogues(
        actions: List<ModesTables.DangoActionRow>,
        stories: List<ModesTables.DangoStoryRow>,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val actFile = File(customAssetsDir, "sumo_dangoAction.bytes").apply {
            writeBytes(ModesTables.serializeDangoActionBytes(actions))
        }
        val stoFile = File(customAssetsDir, "sumo_dangoStory.bytes").apply {
            writeBytes(ModesTables.serializeDangoStoryBytes(stories))
        }
        upsertModeRecord(
            ActiveModeRecord(
                id = "sumo_dialogues::all",
                domain = "sumo",
                kind = "sumo_dialogues",
                targetKey = "all",
                label = "苏摩自定义台词",
                detail = "冒泡台词 ${actions.size} 条 · 出行故事 ${stories.size} 条",
                paramsJson = JSONObject().apply {
                    put("actionPath", actFile.absolutePath)
                    put("storyPath", stoFile.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileConfigPackage(log)
        "已写入 ${actions.size} 条随机台词与 ${stories.size} 条故事文案"
    }

    private fun reconcileSumoMasterAndConfig(log: (String) -> Unit) {
        val list = loadActiveModes()
        val diyRecs = list.filter { it.kind == "sumo_diy" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val b = lm.parsed.bundleByName[ModesTables.SOMUA_MASTER_BUNDLE] ?: return
        val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.bundleName == b.name }

        if (diyRecs.isEmpty()) {
            if (existingOrig != null) {
                skinEngine.commitManifestRebuilt(
                    lm,
                    bundleUpdates = mapOf(b.name to Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)),
                )
            }
            reconcileConfigPackage(log)
            return
        }

        val (_, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, b.name, log)
        val origFhash = existingOrig?.origFhash ?: b.fhash
        val origFcrc = existingOrig?.origFcrc ?: b.fcrc
        val origFsize = existingOrig?.origFsize ?: b.fsize

        val recipes = LinkedHashMap<String, Map<String, String>>()
        for (r in diyRecs) {
            val p = JSONObject(r.paramsJson)
            val po = p.optJSONObject("parts") ?: continue
            val m = LinkedHashMap<String, String>()
            po.keys().forEach { k -> m[k] = po.optString(k, "") }
            recipes[r.targetKey] = m
        }

        val unpacked = UnityFsBundle.unpack(pristine)
        val skelOrig = UnityFsBundle.readAllTextAssets(unpacked, setOf("somua.skel")).values.firstOrNull()
            ?: throw IllegalStateException("somuamodel 中未找到 somua.skel")
        val newSkel = ModesTables.Spine4BinaryTool.remapSomuaSkelBytes(skelOrig, recipes)
        UnityFsBundle.replaceTextAssetsInBundle(unpacked, mapOf("somua.skel" to newSkel))
        val patched = UnityFsBundle.pack(unpacked)

        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(b.name to Triple(nh, nc, ns)))
        val mb = ModeBundleRecord(ModesTables.DEFAULT_PKG, b.name, origFhash, origFcrc, origFsize, nh, nc, ns)
        saveActiveModes(list.map { if (it.kind == "sumo_diy") it.copy(bundles = listOf(mb)) else it })
        reconcileConfigPackage(log)
        log("[苏摩DIY] 已重映射 ${recipes.size} 只混血团子皮肤（somua.skel + SomuaModelConfig）")
    }

    /**
     * Unified transactional rebuilder for ConfigPackage (coexists cleanly with SomuaModelConfig,
     * dangoAction, dangoStory, autocardPlayer, autoCardVideo, mintmark, profilephoto, and pet_skin_poly).
     */
    private fun reconcileConfigPackage(log: (String) -> Unit) {
        val list = loadActiveModes()
        val diyRecs = list.filter { it.kind == "sumo_diy" }
        val dlgRec = list.firstOrNull { it.kind == "sumo_dialogues" }
        val playerCfgRecs = list.filter {
            (it.kind == "ac_player" && JSONObject(it.paramsJson).optBoolean("syncConfig", true)) ||
                it.kind == "lh_diy"
        }
        val mintmarkRecs = list.filter { it.kind == "style_mintmark_rarity" }
        val dynBindRecs = list.filter { it.kind == "style_dynamic_bind" }
        val signboardRecs = list.filter { it.kind == "style_signboard_voice" }
        val skillVoiceRecs = list.filter { it.kind == "style_pet_skill_voice" }

        val lm = skinEngine.loadManifest(ModesTables.CONFIG_PKG)
        val b = lm.parsed.bundles.firstOrNull() ?: return
        val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.pkg == ModesTables.CONFIG_PKG && it.bundleName == b.name }

        if (diyRecs.isEmpty() && dlgRec == null && playerCfgRecs.isEmpty() && mintmarkRecs.isEmpty() &&
            dynBindRecs.isEmpty() && signboardRecs.isEmpty() && skillVoiceRecs.isEmpty()
        ) {
            if (existingOrig != null) {
                skinEngine.commitManifestRebuilt(
                    lm,
                    bundleUpdates = mapOf(b.name to Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)),
                )
            }
            return
        }

        // Preserve any non-mode edits (e.g. monsters/pet_skin_poly) by starting from pristine backup + live monsters/poly overlay.
        val (_, baseBytes) = readPristineBundleBytes(ModesTables.CONFIG_PKG, lm, b.name, log)
        val origFhash = existingOrig?.origFhash ?: b.fhash
        val origFcrc = existingOrig?.origFcrc ?: b.fcrc
        val origFsize = existingOrig?.origFsize ?: b.fsize

        val unpacked = UnityFsBundle.unpack(baseBytes)
        val existingTables = UnityFsBundle.readAllTextAssets(
            unpacked,
            setOf(
                "somuamodelconfig", "autocardplayer", "autocardvideo",
                "mintmark", "profilephoto", "signboard", "petfightskinskillreplace",
            ),
        )
        val overrides = LinkedHashMap<String, ByteArray>()

        // Preserve live monsters / pet_skin_poly edits from AndroidSkinEngine if ConfigPackage is currently patched
        if (existingOrig != null && !b.fhash.equals(origFhash, ignoreCase = true)) {
            try {
                val liveBytes = skinEngine.readBundleBytesOrApk(ModesTables.CONFIG_PKG, b.fhash)
                if (liveBytes != null) {
                    val liveTables = UnityFsBundle.readAllTextAssets(
                        UnityFsBundle.unpack(liveBytes),
                        setOf("monsters", "pet_skin_poly"),
                    )
                    liveTables.forEach { (k, v) -> overrides[k] = v }
                }
            } catch (_: Throwable) {}
        }

        // 1) SomuaModelConfig 9-part visibility toggles for DIY
        if (diyRecs.isNotEmpty()) {
            val smRaw = existingTables.entries.firstOrNull { it.key.equals("SomuaModelConfig", ignoreCase = true) }?.value
            if (smRaw != null) {
                val rows = ModesTables.parseSomuaModelFullBytes(smRaw)
                val byPid = rows.associateBy { it.petId.toString() }
                for (r in diyRecs) {
                    val row = byPid[r.targetKey] ?: continue
                    val po = JSONObject(r.paramsJson).optJSONObject("parts") ?: continue
                    for ((pk, idx) in ModesTables.SOMUA_MODEL_PART_INT_INDEX) {
                        row.ints[idx] = if (po.optString(pk, "").isNotBlank()) 1 else 0
                    }
                }
                overrides["SomuaModelConfig"] = ModesTables.serializeSomuaModelFullBytes(rows)
            }
        }

        // 2) dangoAction & dangoStory
        if (dlgRec != null) {
            val p = JSONObject(dlgRec.paramsJson)
            File(p.optString("actionPath", "")).takeIf { it.isFile }?.let { overrides["dangoAction"] = it.readBytes() }
            File(p.optString("storyPath", "")).takeIf { it.isFile }?.let { overrides["dangoStory"] = it.readBytes() }
        }

        // 3) autocardPlayer action/offset/rarity-tier(u0,u3) sync for LittleHero swap & DIY (critical for elimination video!)
        if (playerCfgRecs.isNotEmpty()) {
            val apRaw = existingTables.entries.firstOrNull { it.key.equals("autocardPlayer", ignoreCase = true) }?.value
            if (apRaw != null) {
                val rows = ModesTables.parseAutocardPlayerBytes(apRaw)
                val byId = rows.associateBy { it.id.toString() }
                for (r in playerCfgRecs) {
                    val p = JSONObject(r.paramsJson)
                    val dst = byId[r.targetKey] ?: continue
                    val srcId = if (r.kind == "lh_diy") p.optString("shellId", "") else p.optString("sourceId", "")
                    val src = byId[srcId] ?: continue
                    dst.u0 = src.u0
                    dst.u3 = src.u3
                    dst.offset = src.offset
                    dst.sp1 = src.sp1; dst.sp2 = src.sp2; dst.sp3 = src.sp3
                    dst.acts = src.acts; dst.atk = src.atk; dst.atkSp = src.atkSp
                }
                overrides["autocardPlayer"] = ModesTables.serializeAutocardPlayerBytes(rows)
            }
        }

        // 4) autoCardVideo.bytes: clone CV voice trigger rows for virtual CV LittleHero DIY targets (mirrors PC v1.3.1)
        val cvClonePairs = playerCfgRecs.mapNotNull { r ->
            if (r.kind != "lh_diy") return@mapNotNull null
            val p = JSONObject(r.paramsJson)
            val tid = r.targetKey.toIntOrNull() ?: return@mapNotNull null
            val cvSrc = p.optString("cvSourcePlayerId", "").toIntOrNull() ?: return@mapNotNull null
            if (tid != cvSrc) tid to cvSrc else null
        }
        if (cvClonePairs.isNotEmpty()) {
            val avRaw = existingTables.entries.firstOrNull { it.key.equals("autoCardVideo", ignoreCase = true) }?.value
            if (avRaw != null) {
                val cvRows = ModesTables.parseAutocardVideoBytes(avRaw).toMutableList()
                var maxId = cvRows.maxOfOrNull { it.id } ?: 0
                var clonedAny = false
                for ((tPid, sPid) in cvClonePairs) {
                    if (cvRows.any { it.playerId == tPid }) continue
                    val srcRows = cvRows.filter { it.playerId == sPid }
                    for (sr in srcRows) {
                        maxId++
                        cvRows.add(sr.copy(id = maxId, playerId = tPid))
                        clonedAny = true
                    }
                }
                if (clonedAny) {
                    overrides["autoCardVideo"] = ModesTables.serializeAutocardVideoBytes(cvRows)
                }
            }
        }

        // 5) mintmark.bytes: 4-byte in-place rarity tier patching (supports same-name multi-ID sync)
        if (mintmarkRecs.isNotEmpty()) {
            val mmRaw = existingTables.entries.firstOrNull { it.key.equals("mintmark", ignoreCase = true) }?.value
            if (mmRaw != null) {
                val edits = LinkedHashMap<Int, Int>()
                for (r in mintmarkRecs) {
                    val p = JSONObject(r.paramsJson)
                    val rarity = p.optInt("rarity", 5)
                    val idsArr = p.optJSONArray("ids")
                    if (idsArr != null && idsArr.length() > 0) {
                        for (i in 0 until idsArr.length()) {
                            val mid = idsArr.optInt(i, 0)
                            if (mid > 0) edits[mid] = rarity
                        }
                    } else {
                        r.targetKey.toIntOrNull()?.let { edits[it] = rarity }
                    }
                }
                if (edits.isNotEmpty()) {
                    overrides["mintmark"] = StyleTables.patchMintmarkRarities(mmRaw, edits)
                }
            }
        }

        // 6) profilephoto.bytes: static -> official dynamic Spine bindings (namecard/avatar/frame/emoji)
        if (dynBindRecs.isNotEmpty()) {
            val ppRaw = existingTables.entries.firstOrNull { it.key.equals("profilephoto", ignoreCase = true) }?.value
            if (ppRaw != null) {
                val ovMap = LinkedHashMap<String, String>()
                for (r in dynBindRecs) {
                    val p = JSONObject(r.paramsJson)
                    val cat = p.optString("category", "")
                    val iconId = p.optString("iconId", "")
                    val spineKey = p.optString("spineKey", "")
                    if (cat.isNotEmpty() && iconId.isNotEmpty() && spineKey.isNotEmpty()) {
                        ovMap["$cat:$iconId"] = spineKey
                    }
                }
                if (ovMap.isNotEmpty()) {
                    overrides["profilephoto"] = StyleTables.patchProfilePhotoDynamicBindings(ppRaw, ovMap)
                }
            }
        }

        // 7) Signboard.bytes: Main-screen lobby voice & custom bubble dialogue
        if (signboardRecs.isNotEmpty()) {
            val sbRaw = existingTables.entries.firstOrNull { it.key.equals("Signboard", ignoreCase = true) }?.value
            if (sbRaw != null) {
                val items = StyleTables.parseSignboardBytes(sbRaw).toMutableList()
                var nextId = (items.maxOfOrNull { it.id } ?: 1000) + 1
                for (r in signboardRecs) {
                    val p = JSONObject(r.paramsJson)
                    val monId = p.optInt("petId", 0)
                    val text = p.optString("bubbleText", "")
                    val voiceId = p.optString("voiceId", "")
                    if (monId <= 0) continue
                    val recId = p.optInt("recId", 0).takeIf { it > 0 } ?: nextId++
                    items.removeAll { it.id == recId }
                    items.add(
                        StyleTables.SignboardRecord(
                            id = recId,
                            monId = monId,
                            content = text.ifBlank { "……" },
                            voice = voiceId,
                            x = 260,
                            y = 160,
                        )
                    )
                }
                overrides["Signboard"] = StyleTables.buildSignboardBytes(items)
            }
        }

        // 8) PetFightSkinSkillReplace.bytes: Skill 5-slot voice routing
        if (skillVoiceRecs.isNotEmpty()) {
            val srRaw = existingTables.entries.firstOrNull { it.key.equals("PetFightSkinSkillReplace", ignoreCase = true) }?.value
            if (srRaw != null) {
                val items = StyleTables.parseSkillReplaceBytes(srRaw).toMutableList()
                for (r in skillVoiceRecs) {
                    val p = JSONObject(r.paramsJson)
                    val pid = p.optInt("petId", 0)
                    val sid = p.optInt("skillId", 0)
                    val vsid = p.optInt("virtualSkillId", 0)
                    val act = p.optString("actionName", "")
                    if (pid <= 0 || sid <= 0 || vsid <= 0) continue
                    items.removeAll { it.petId == pid && it.skill?.id == sid }
                    items.add(
                        StyleTables.SkillReplaceRecord(
                            petId = pid,
                            skill = StyleTables.SkillReplaceSkill(action = act, id = sid, replaceId = vsid),
                            skinId = if (pid >= 1_400_000) pid else 0,
                        )
                    )
                }
                overrides["PetFightSkinSkillReplace"] = StyleTables.buildSkillReplaceBytes(items)
            }
        }

        if (overrides.isEmpty()) return
        UnityFsBundle.replaceTextAssetsInBundle(unpacked, overrides)
        val patched = UnityFsBundle.pack(unpacked)
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.CONFIG_PKG, patched)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(b.name to Triple(nh, nc, ns)))

        val mb = ModeBundleRecord(ModesTables.CONFIG_PKG, b.name, origFhash, origFcrc, origFsize, nh, nc, ns)
        val updated = list.map { r ->
            if (r.kind == "sumo_dialogues" || r.kind == "style_mintmark_rarity" || r.kind == "style_dynamic_bind") {
                r.copy(bundles = listOf(mb))
            } else if (r.kind == "sumo_diy" || r.kind == "ac_player" || r.kind == "lh_diy" ||
                r.kind == "style_signboard_voice" || r.kind == "style_pet_skill_voice"
            ) {
                val others = r.bundles.filterNot { it.pkg == ModesTables.CONFIG_PKG }
                r.copy(bundles = others + mb)
            } else r
        }
        saveActiveModes(updated)
    }

    // ------------------------------------------------------------------
    // 8. AutoCard Operations (Board, LittleHero, Cards & Skins, Roles)
    // ------------------------------------------------------------------
    fun swapAutocardScene(
        targetRes: String,
        sourceRes: String,
        targetName: String,
        sourceName: String,
        syncBg: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        require(targetRes != sourceRes) { "目标与来源棋盘不能相同" }
        upsertModeRecord(
            ActiveModeRecord(
                id = "ac_scene::$targetRes",
                domain = "autocard",
                kind = "ac_scene",
                targetKey = targetRes,
                label = "群星牌棋盘：$targetName",
                detail = "→ $sourceName" + if (syncBg) "（含选图预览）" else "",
                paramsJson = JSONObject().apply {
                    put("targetRes", targetRes); put("sourceRes", sourceRes); put("syncBg", syncBg)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileAutocardScenes(log)
        clearPreviewCache()
        "已将棋盘「$targetName」替换为「$sourceName」"
    }

    private fun reconcileAutocardScenes(log: (String) -> Unit) {
        val list = loadActiveModes()
        val recs = list.filter { it.kind == "ac_scene" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val cbB = lm.parsed.bundleByName[ModesTables.AUTOCARD_COMBATBOARD_BUNDLE] ?: return
        val bgB = lm.parsed.bundleByName[ModesTables.AUTOCARD_SCENE_BG_BUNDLE]

        val origCb = list.flatMap { it.bundles }.firstOrNull { it.bundleName == cbB.name }
        val origBg = bgB?.let { bb -> list.flatMap { it.bundles }.firstOrNull { it.bundleName == bb.name } }

        if (recs.isEmpty()) {
            val upd = LinkedHashMap<String, Triple<String, String, Long>>()
            if (origCb != null) upd[cbB.name] = Triple(origCb.origFhash, origCb.origFcrc, origCb.origFsize)
            if (bgB != null && origBg != null) upd[bgB.name] = Triple(origBg.origFhash, origBg.origFcrc, origBg.origFsize)
            if (upd.isNotEmpty()) skinEngine.commitManifestRebuilt(lm, bundleUpdates = upd)
            return
        }

        val (_, cbPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, cbB.name, log)
        val keyMap = LinkedHashMap<String, String>()
        val depUpds = LinkedHashMap<String, IntArray>()
        for (r in recs) {
            val p = JSONObject(r.paramsJson)
            val tPath = ModesTables.combatBoardPrefabPath(p.getString("targetRes"))
            val sPath = ModesTables.combatBoardPrefabPath(p.getString("sourceRes"))
            keyMap[tPath] = sPath
            lm.parsed.findAssetRecord(sPath)?.let { depUpds[tPath] = it.dependIds }
        }
        val cbPatched = UnityFsBundle.remapContainerKeysInBundle(cbPristine, keyMap)
        val (cbH, cbC, cbS) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, cbPatched)
        val bUpds = linkedMapOf(cbB.name to Triple(cbH, cbC, cbS))
        val newRecBundles = mutableListOf(
            ModeBundleRecord(ModesTables.DEFAULT_PKG, cbB.name, origCb?.origFhash ?: cbB.fhash, origCb?.origFcrc ?: cbB.fcrc, origCb?.origFsize ?: cbB.fsize, cbH, cbC, cbS)
        )

        val bgRecs = recs.filter { JSONObject(it.paramsJson).optBoolean("syncBg", true) }
        if (bgB != null && bgRecs.isNotEmpty()) {
            val (_, bgPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bgB.name, log)
            val bgUnpacked = UnityFsBundle.unpack(bgPristine)
            val rawSwaps = LinkedHashMap<String, UnityFsBundle.RawTextureEntry>()
            for (r in bgRecs) {
                val p = JSONObject(r.paramsJson)
                rawSwaps[p.getString("targetRes")] = UnityFsBundle.extractTextureRawEntry(bgUnpacked, p.getString("sourceRes"))
            }
            val bgPatched = UnityFsBundle.patchTexturesInBundle(bgPristine, rawSwaps = rawSwaps)
            val (bgH, bgC, bgS) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, bgPatched)
            bUpds[bgB.name] = Triple(bgH, bgC, bgS)
            newRecBundles.add(
                ModeBundleRecord(ModesTables.DEFAULT_PKG, bgB.name, origBg?.origFhash ?: bgB.fhash, origBg?.origFcrc ?: bgB.fcrc, origBg?.origFsize ?: bgB.fsize, bgH, bgC, bgS)
            )
        }
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = bUpds, assetDependUpdates = depUpds)
        saveActiveModes(list.map { if (it.kind == "ac_scene") it.copy(bundles = newRecBundles) else it })
        log("[群星牌棋盘] 已应用 ${recs.size} 条棋盘替换")
    }

    fun swapAutocardPlayer(
        targetId: String,
        targetRes: String,
        targetName: String,
        sourceId: String,
        sourceRes: String,
        sourceName: String,
        syncUi: Boolean = true,
        syncConfig: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        require(targetId != sourceId) { "目标与来源小小精灵不能相同" }
        upsertModeRecord(
            ActiveModeRecord(
                id = "ac_player::$targetId",
                domain = "autocard",
                kind = "ac_player",
                targetKey = targetId,
                label = "小小精灵：$targetName",
                detail = "→ $sourceName" + (if (syncUi) " · 含UI" else "") + (if (syncConfig) " · 含动作配置" else ""),
                paramsJson = JSONObject().apply {
                    put("targetId", targetId); put("targetRes", targetRes)
                    put("sourceId", sourceId); put("sourceRes", sourceRes)
                    put("syncUi", syncUi); put("syncConfig", syncConfig)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileLittleHeroAndUiBundles(log)
        reconcileConfigPackage(log)
        clearPreviewCache()
        "已将小小精灵「$targetName」替换为「$sourceName」"
    }

    fun injectLittleHeroUiSlot(
        playerId: String,
        playerName: String,
        slotPrefix: String,
        slotLabel: String,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val key = "${slotPrefix}_$playerId"
        val f = saveCustomPngFile("lh_ui_$key", bitmap)
        upsertModeRecord(
            ActiveModeRecord(
                id = "lh_ui::$key",
                domain = "littlehero",
                kind = "lh_ui",
                targetKey = key,
                label = "小小精灵UI：$playerName",
                detail = "$slotLabel 自定义图片",
                paramsJson = JSONObject().apply {
                    put("playerId", playerId); put("slotPrefix", slotPrefix); put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileLittleHeroAndUiBundles(log)
        clearPreviewCache()
        "已替换「$playerName」的 $slotLabel"
    }

    /**
     * Top-tier LittleHero DIY assembly (mirrors PC v1.3.1):
     * - Keeps shell's prefab & Timeline AnimationReferenceAssets intact;
     * - Rewires shell's meta bundle to model's shared Spine bundle;
     * - Clones missing shell animation names inside model's .skel;
     * - Optionally clones a CV bundle into a virtual `art_autocard_audio_cv_littlehero_<targetId>` bundle;
     * - Optionally binds a chosen淘汰大招 VideoClip & syncs UI 4 slots + autocardPlayer.bytes!
     */
    fun applyLittleHeroDiy(
        targetId: String,
        targetRes: String,
        targetName: String,
        modelId: String,
        modelRes: String,
        modelName: String,
        shellId: String,
        shellRes: String,
        shellName: String,
        cvSourcePlayerId: String = "",
        videoClipName: String = "",
        syncUiFromModel: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val detail = buildString {
            append("外观:$modelName + 特效壳:$shellName")
            if (cvSourcePlayerId.isNotEmpty()) append(" + CV:#$cvSourcePlayerId")
            if (videoClipName.isNotEmpty()) append(" + 大招视频")
        }
        upsertModeRecord(
            ActiveModeRecord(
                id = "lh_diy::$targetId",
                domain = "littlehero",
                kind = "lh_diy",
                targetKey = targetId,
                label = "顶配DIY：$targetName",
                detail = detail,
                paramsJson = JSONObject().apply {
                    put("targetId", targetId); put("targetRes", targetRes)
                    put("modelId", modelId); put("modelRes", modelRes)
                    put("shellId", shellId); put("shellRes", shellRes)
                    put("cvSourcePlayerId", cvSourcePlayerId)
                    put("videoClipName", videoClipName)
                    put("syncUiFromModel", syncUiFromModel)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileLittleHeroAndUiBundles(log)
        reconcileConfigPackage(log)
        clearPreviewCache()
        "顶配 DIY 已生效：$targetName（$detail），请大退重启游戏体验！"
    }

    private fun reconcileLittleHeroAndUiBundles(log: (String) -> Unit) {
        val list = loadActiveModes()
        val swapRecs = list.filter { it.kind == "ac_player" }
        val diyRecs = list.filter { it.kind == "lh_diy" }
        val uiRecs = list.filter { it.kind == "lh_ui" }

        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val lhB = lm.parsed.bundleByName[ModesTables.AUTOCARD_LITTLEHERO_BUNDLE] ?: return
        val mpB = lm.parsed.bundleByName[ModesTables.AUTOCARD_MINIPET_BUNDLE]

        val bUpds = LinkedHashMap<String, Triple<String, String, Long>>()
        val depUpds = LinkedHashMap<String, IntArray>()
        val extraBundles = ArrayList<YooManifest.BundleRecord>()
        val extraAssets = ArrayList<YooManifest.AssetRecord>()
        val bundleRecordsMap = LinkedHashMap<String, ModeBundleRecord>()

        fun origOf(bn: String): ModeBundleRecord? =
            list.flatMap { it.bundles }.firstOrNull { it.bundleName == bn && !it.isVirtual }

        // 1) art_autocard_littlehero prefab container remaps + video swaps
        val lhKeyMap = LinkedHashMap<String, String>()
        val videoClipOverrides = LinkedHashMap<String, Pair<String, Long>>()

        for (r in swapRecs) {
            val p = JSONObject(r.paramsJson)
            val tPath = ModesTables.littleHeroPrefabPath(p.getString("targetRes"))
            val sPath = ModesTables.littleHeroPrefabPath(p.getString("sourceRes"))
            lhKeyMap[tPath] = sPath
            lm.parsed.findAssetRecord(sPath)?.let { depUpds[tPath] = it.dependIds }
        }

        val vClipCache: Pair<String, Map<String, Long>>? by lazy {
            val vb = lm.parsed.bundleByName[ModesTables.AUTOCARD_VIDEO_BUNDLE] ?: return@lazy null
            val vBytes = skinEngine.ensureBundleCached(ModesTables.DEFAULT_PKG, vb, log)
            UnityFsBundle.extractCabAndVideoClipPids(vBytes)
        }

        // Process DIY: rewire shell meta bundle -> model share bundle + clone .skel anims + optional virtual CV
        for (r in diyRecs) {
            val p = JSONObject(r.paramsJson)
            val tId = p.getString("targetId")
            val tRes = p.getString("targetRes")
            val mRes = p.getString("modelRes")
            val sRes = p.getString("shellRes")
            val cvSrcId = p.optString("cvSourcePlayerId", "")
            val vidClip = p.optString("videoClipName", "")

            val tPath = ModesTables.littleHeroPrefabPath(tRes)
            val sPath = ModesTables.littleHeroPrefabPath(sRes)
            if (!tPath.equals(sPath, ignoreCase = true)) {
                lhKeyMap[tPath] = sPath
            }
            val sDeps = lm.parsed.findAssetRecord(sPath)?.dependIds?.toMutableSet() ?: LinkedHashSet()

            // Rewire shell meta bundle to point to model share bundle when model != shell
            if (!mRes.equals(sRes, ignoreCase = true)) {
                val sMetaBn = ModesTables.spineCharMetaBundle(sRes)
                val mMetaBn = ModesTables.spineCharMetaBundle(mRes)
                val mShareBn = ModesTables.spineCharShareBundle(mRes)
                val (sMetaB, sMetaPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, sMetaBn, log)
                val (_, mMetaPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, mMetaBn, log)
                val (rewiredMeta, shellAnims) = UnityFsBundle.rewireLittleHeroMetaBundle(sMetaPristine, mMetaPristine)
                val (mh, mc, ms) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, rewiredMeta)
                bUpds[sMetaBn] = Triple(mh, mc, ms)
                val origMeta = origOf(sMetaBn)
                bundleRecordsMap[sMetaBn] = ModeBundleRecord(
                    ModesTables.DEFAULT_PKG, sMetaBn,
                    origMeta?.origFhash ?: sMetaB.fhash, origMeta?.origFcrc ?: sMetaB.fcrc, origMeta?.origFsize ?: sMetaB.fsize,
                    mh, mc, ms,
                )

                // Clone missing shell animation names inside model's .skel so Timeline clips play smoothly
                val (mShareB, mSharePristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, mShareBn, log)
                val mShareUnpacked = UnityFsBundle.unpack(mSharePristine)
                val skelEntry = UnityFsBundle.readAllTextAssets(mShareUnpacked)
                    .entries.firstOrNull { it.key.lowercase().endsWith(".skel") }
                if (skelEntry != null && shellAnims.isNotEmpty()) {
                    val nativeAnims = ModesTables.Spine4BinaryTool.listSpine4Animations(skelEntry.value)
                    val fallbackAttack = nativeAnims.firstOrNull { it == "attack" } ?: nativeAnims.firstOrNull { it == "stay" } ?: nativeAnims.firstOrNull() ?: ""
                    val fallbackStay = nativeAnims.firstOrNull { it == "stay" } ?: nativeAnims.firstOrNull() ?: ""
                    val aliasMap = LinkedHashMap<String, String>()
                    for (an in shellAnims) {
                        if (an !in nativeAnims) {
                            val src = when {
                                an.contains("attack", ignoreCase = true) || an.contains("sp", ignoreCase = true) -> fallbackAttack
                                else -> fallbackStay
                            }
                            if (src.isNotEmpty()) aliasMap[an] = src
                        }
                    }
                    if (aliasMap.isNotEmpty()) {
                        val clonedSkel = ModesTables.Spine4BinaryTool.cloneSpine4Animations(skelEntry.value, aliasMap)
                        UnityFsBundle.replaceTextAssetsInBundle(mShareUnpacked, mapOf(skelEntry.key to clonedSkel))
                        val patchedShare = UnityFsBundle.pack(mShareUnpacked)
                        val (sh, sc, ss) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patchedShare)
                        bUpds[mShareBn] = Triple(sh, sc, ss)
                        val origShare = origOf(mShareBn)
                        bundleRecordsMap[mShareBn] = ModeBundleRecord(
                            ModesTables.DEFAULT_PKG, mShareBn,
                            origShare?.origFhash ?: mShareB.fhash, origShare?.origFcrc ?: mShareB.fcrc, origShare?.origFsize ?: mShareB.fsize,
                            sh, sc, ss,
                        )
                    }
                }
                val sShareB = lm.parsed.bundleByName[ModesTables.spineCharShareBundle(sRes)]
                val mMetaB = lm.parsed.bundleByName[mMetaBn]
                if (mMetaB != null) sDeps.add(mMetaB.index)
                sDeps.add(mShareB.index)
                // Replace shell's own share bundle dependency with model's share bundle (mirrors PC modes_engine.py)
                lm.parsed.assetRecords.filter { it.bundleId == sMetaB.index }.forEach { ar ->
                    val newD = ArrayList<Int>(ar.dependIds.size + 1)
                    var replaced = false
                    for (did in ar.dependIds) {
                        if (sShareB != null && did == sShareB.index) {
                            if (mShareB.index !in newD) newD.add(mShareB.index)
                            replaced = true
                        } else if (did !in newD) {
                            newD.add(did)
                        }
                    }
                    if (!replaced && mShareB.index !in newD) newD.add(mShareB.index)
                    depUpds[ar.assetPath] = newD.toIntArray()
                }
            }

            // Only patch shell prefab VideoPlayer when user explicitly chose a different clip than shell's native video
            val shellNativeVideo = ModesTables.LH_VIDEO_BY_PLAYER_ID[p.optString("shellId", "")] ?: ""
            if (vidClip.isNotEmpty() && !vidClip.equals(shellNativeVideo, ignoreCase = true)) {
                val vc = vClipCache
                val clipPid = vc?.second?.get(vidClip.lowercase())
                if (vc != null && clipPid != null) {
                    videoClipOverrides[sRes] = vc.first to clipPid
                    lm.parsed.bundleByName[ModesTables.AUTOCARD_VIDEO_BUNDLE]?.let { sDeps.add(it.index) }
                }
            }

            // Optional virtual CV bundle registration (e.g. clone #4 -> #1)
            if (cvSrcId.isNotEmpty() && cvSrcId != tId) {
                val srcCvBn = ModesTables.cvBundleName(cvSrcId)
                val dstCvBn = ModesTables.cvBundleName(tId)
                if (lm.parsed.bundleByName.containsKey(srcCvBn)) {
                    val (_, srcCvBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, srcCvBn, log)
                    val (retargetedCv, cvAssetPaths) = UnityFsBundle.retargetCvBundleBytes(srcCvBytes, tId, cvSrcId)
                    val (ch, cc, cs) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, retargetedCv)
                    val existingDst = lm.parsed.bundleByName[dstCvBn]
                    if (existingDst != null) {
                        bUpds[dstCvBn] = Triple(ch, cc, cs)
                        val o = origOf(dstCvBn)
                        bundleRecordsMap[dstCvBn] = ModeBundleRecord(
                            ModesTables.DEFAULT_PKG, dstCvBn,
                            o?.origFhash ?: existingDst.fhash, o?.origFcrc ?: existingDst.fcrc, o?.origFsize ?: existingDst.fsize,
                            ch, cc, cs,
                        )
                    } else {
                        val newBid = lm.parsed.bundles.size + extraBundles.size
                        val srcRec = lm.parsed.bundleByName[srcCvBn]!!
                        extraBundles.add(
                            YooManifest.BundleRecord(
                                index = newBid, name = dstCvBn, unityCrc = 0,
                                fhash = ch, fcrc = cc, fsize = cs,
                                isRaw = srcRec.isRaw, loadMethod = srcRec.loadMethod,
                                tags = emptyList(), refIds = IntArray(0),
                                off = 0, fhashOff = 0, fcrcOff = 0, fsizeOff = 0,
                            )
                        )
                        for (ap in cvAssetPaths) {
                            extraAssets.add(YooManifest.AssetRecord("", ap, "", newBid, IntArray(0)))
                        }
                        bundleRecordsMap[dstCvBn] = ModeBundleRecord(
                            ModesTables.DEFAULT_PKG, dstCvBn, "", "", 0L, ch, cc, cs,
                            isVirtual = true, addedAssets = cvAssetPaths,
                        )
                    }
                }
            }

            depUpds[tPath] = sDeps.toIntArray()
        }

        // Apply art_autocard_littlehero changes if any
        if (lhKeyMap.isNotEmpty() || videoClipOverrides.isNotEmpty()) {
            val (_, lhPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, lhB.name, log)
            var bytes = lhPristine
            if (videoClipOverrides.isNotEmpty()) bytes = UnityFsBundle.patchLittleHeroPrefabVideo(bytes, videoClipOverrides)
            if (lhKeyMap.isNotEmpty()) bytes = UnityFsBundle.remapContainerKeysInBundle(bytes, lhKeyMap)
            val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, bytes)
            bUpds[lhB.name] = Triple(nh, nc, ns)
            val origLh = origOf(lhB.name)
            bundleRecordsMap[lhB.name] = ModeBundleRecord(
                ModesTables.DEFAULT_PKG, lhB.name,
                origLh?.origFhash ?: lhB.fhash, origLh?.origFcrc ?: lhB.fcrc, origLh?.origFsize ?: lhB.fsize,
                nh, nc, ns,
            )
        } else {
            origOf(lhB.name)?.let { bUpds[lhB.name] = Triple(it.origFhash, it.origFcrc, it.origFsize) }
        }

        // 2) art_autocard_texture_minipet UI 4-slot swaps & custom injections
        if (mpB != null) {
            val uiSwaps = LinkedHashMap<String, String>() // dstTexName -> srcTexName
            for (r in swapRecs) {
                val p = JSONObject(r.paramsJson)
                if (!p.optBoolean("syncUi", true)) continue
                val tid = p.getString("targetId"); val sid = p.getString("sourceId")
                for (slot in ModesTables.LH_UI_SLOTS) uiSwaps["${slot.prefix}_$tid"] = "${slot.prefix}_$sid"
            }
            for (r in diyRecs) {
                val p = JSONObject(r.paramsJson)
                if (!p.optBoolean("syncUiFromModel", true)) continue
                val tid = p.getString("targetId"); val mid = p.getString("modelId")
                if (tid != mid) {
                    for (slot in ModesTables.LH_UI_SLOTS) uiSwaps["${slot.prefix}_$tid"] = "${slot.prefix}_$mid"
                }
            }

            if (uiSwaps.isNotEmpty() || uiRecs.isNotEmpty()) {
                val (_, mpPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, mpB.name, log)
                val mpUnpacked = UnityFsBundle.unpack(mpPristine)
                val rawSwaps = LinkedHashMap<String, UnityFsBundle.RawTextureEntry>()
                for ((dstT, srcT) in uiSwaps) {
                    try { rawSwaps[dstT] = UnityFsBundle.extractTextureRawEntry(mpUnpacked, srcT) } catch (_: Throwable) {}
                }
                val customs = LinkedHashMap<String, UnityFsBundle.CustomTextureSpec>()
                val toRecycle = ArrayList<Bitmap>()
                try {
                    for (r in uiRecs) {
                        val p = JSONObject(r.paramsJson)
                        val pref = p.getString("slotPrefix")
                        val spec = ModesTables.LH_UI_SLOTS.firstOrNull { it.prefix == pref } ?: continue
                        val f = File(p.optString("pngPath", ""))
                        if (f.isFile) {
                            val bmp = BitmapFactory.decodeFile(f.absolutePath) ?: continue
                            toRecycle.add(bmp)
                            customs[r.targetKey] = UnityFsBundle.CustomTextureSpec(bmp, spec.width, spec.height, spec.fitMode)
                            rawSwaps.remove(r.targetKey)
                        }
                    }
                    val mpPatched = UnityFsBundle.patchTexturesInBundle(mpPristine, rawSwaps, customs)
                    val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, mpPatched)
                    bUpds[mpB.name] = Triple(nh, nc, ns)
                    val origMp = origOf(mpB.name)
                    bundleRecordsMap[mpB.name] = ModeBundleRecord(
                        ModesTables.DEFAULT_PKG, mpB.name,
                        origMp?.origFhash ?: mpB.fhash, origMp?.origFcrc ?: mpB.fcrc, origMp?.origFsize ?: mpB.fsize,
                        nh, nc, ns,
                    )
                } finally {
                    toRecycle.forEach { it.recycle() }
                }
            } else {
                origOf(mpB.name)?.let { bUpds[mpB.name] = Triple(it.origFhash, it.origFcrc, it.origFsize) }
            }
        }

        if (bUpds.isNotEmpty() || depUpds.isNotEmpty() || extraBundles.isNotEmpty()) {
            skinEngine.commitManifestRebuilt(
                lm,
                bundleUpdates = bUpds,
                extraAssets = extraAssets,
                assetDependUpdates = depUpds,
                extraBundles = extraBundles,
            )
        }

        val allNewBundles = bundleRecordsMap.values.toList()
        saveActiveModes(
            list.map { r ->
                if (r.kind == "ac_player" || r.kind == "lh_diy" || r.kind == "lh_ui") {
                    val cfgParts = r.bundles.filter { it.pkg == ModesTables.CONFIG_PKG }
                    r.copy(bundles = allNewBundles + cfgParts)
                } else r
            }
        )
        log("[小小精灵] 已同步更新 ${allNewBundles.size} 个资源包")
    }

    fun swapAutocardCard(
        targetCardRes: String,
        targetName: String,
        sourceCardRes: String,
        sourceName: String,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        require(targetCardRes != sourceCardRes) { "目标与来源卡牌不能相同" }
        upsertModeRecord(
            ActiveModeRecord(
                id = "ac_card::$targetCardRes",
                domain = "autocard",
                kind = "ac_card",
                targetKey = targetCardRes,
                label = "群星牌卡面：$targetName",
                detail = "→ $sourceName ($sourceCardRes)",
                paramsJson = JSONObject().apply {
                    put("mode", "swap"); put("sourceCardRes", sourceCardRes)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileAutocardCards(log)
        clearPreviewCache()
        "已将卡面「$targetName」替换为「$sourceName」"
    }

    fun injectAutocardCard(
        targetCardRes: String,
        targetName: String,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val f = saveCustomPngFile("ac_card_$targetCardRes", bitmap)
        upsertModeRecord(
            ActiveModeRecord(
                id = "ac_card::$targetCardRes",
                domain = "autocard",
                kind = "ac_card",
                targetKey = targetCardRes,
                label = "自定义卡面：$targetName",
                detail = "340×512 自定义图",
                paramsJson = JSONObject().apply {
                    put("mode", "custom"); put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileAutocardCards(log)
        clearPreviewCache()
        "已将「$targetName」卡面替换为自定义图片"
    }

    private fun reconcileAutocardCards(log: (String) -> Unit) {
        val list = loadActiveModes()
        val recs = list.filter { it.kind == "ac_card" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val prevCardBundles = list.filter { it.kind == "ac_card" }.flatMap { it.bundles }.associateBy { it.bundleName }

        // Group card edits by target cards_N bundle
        val byTargetBundle = LinkedHashMap<String, MutableList<ActiveModeRecord>>()
        for (r in recs) {
            val hit = lm.parsed.findAsset(ModesTables.cardAssetPath(r.targetKey)) ?: continue
            byTargetBundle.getOrPut(hit.second.name) { ArrayList() }.add(r)
        }

        val bUpds = LinkedHashMap<String, Triple<String, String, Long>>()
        val depUpds = LinkedHashMap<String, IntArray>()
        val activeBundleRecs = LinkedHashMap<String, ModeBundleRecord>()
        val staticLegendaryCards = LinkedHashMap<String, Pair<String, Long>>() // cardRes -> (cab, spritePid)
        val foilKeyMap = LinkedHashMap<String, String>()
        val matBundle = lm.parsed.bundleByName[ModesTables.AUTOCARD_MATERIAL_BUNDLE]
        val matAssetsLower = if (matBundle != null) {
            lm.parsed.assets.filter { it.second == matBundle.index }.map { it.first.lowercase() }.toSet()
        } else emptySet()

        val unpackedCache = HashMap<String, UnityFsBundle.Bundle>()
        val toRecycle = ArrayList<Bitmap>()
        try {
            for ((bn, group) in byTargetBundle) {
                val (tb, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bn, log)
                val rawSwaps = LinkedHashMap<String, UnityFsBundle.RawTextureEntry>()
                val customs = LinkedHashMap<String, UnityFsBundle.CustomTextureSpec>()

                for (r in group) {
                    val p = JSONObject(r.paramsJson)
                    if (p.optString("mode") == "swap") {
                        val sRes = p.getString("sourceCardRes")
                        val sHit = lm.parsed.findAsset(ModesTables.cardAssetPath(sRes))
                            ?: throw IllegalStateException("未找到来源卡面: $sRes")
                        val sUnpacked = unpackedCache.getOrPut(sHit.second.name) {
                            UnityFsBundle.unpack(readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, sHit.second.name, log).second)
                        }
                        rawSwaps[r.targetKey] = UnityFsBundle.extractTextureRawEntry(sUnpacked, sRes)
                        // Check epic foil material swap if both exist
                        val tFoil = "assets/art/autocard/material/${r.targetKey.lowercase()}.mat"
                        val sFoil = "assets/art/autocard/material/${sRes.lowercase()}.mat"
                        if (tFoil in matAssetsLower && sFoil in matAssetsLower) foilKeyMap[tFoil] = sFoil
                    } else {
                        val f = File(p.optString("pngPath", ""))
                        if (f.isFile) {
                            val bmp = BitmapFactory.decodeFile(f.absolutePath) ?: continue
                            toRecycle.add(bmp)
                            customs[r.targetKey] = UnityFsBundle.CustomTextureSpec(bmp, 340, 512, fitMode = "cover")
                        }
                    }
                    // If target card has a legendary Spine UI prefab, switch it to static branch so new card art shows!
                    val uiPath = ModesTables.uiCardPrefabPath(r.targetKey)
                    if (lm.parsed.findAsset(uiPath) != null) {
                        val (cab, spPid) = UnityFsBundle.extractCabAndSpritePid(pristine, r.targetKey)
                        staticLegendaryCards[r.targetKey] = cab to spPid
                        val uiRec = lm.parsed.findAssetRecord(uiPath)
                        if (uiRec != null && tb.index !in uiRec.dependIds) {
                            depUpds[uiRec.assetPath] = uiRec.dependIds + tb.index
                        }
                        lm.parsed.findAssetRecord(ModesTables.uiCardBookPrefabPath(r.targetKey))?.let { bkRec ->
                            if (tb.index !in bkRec.dependIds) depUpds[bkRec.assetPath] = bkRec.dependIds + tb.index
                        }
                    }
                }

                val patched = UnityFsBundle.patchTexturesInBundle(pristine, rawSwaps, customs)
                val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
                bUpds[bn] = Triple(nh, nc, ns)
                val prev = prevCardBundles[bn]
                activeBundleRecs[bn] = ModeBundleRecord(
                    ModesTables.DEFAULT_PKG, bn,
                    prev?.origFhash ?: tb.fhash, prev?.origFcrc ?: tb.fcrc, prev?.origFsize ?: tb.fsize,
                    nh, nc, ns,
                )
            }

            // Switch legendary Spine card prefabs to static when overwritten
            if (staticLegendaryCards.isNotEmpty()) {
                lm.parsed.bundleByName[ModesTables.AUTOCARD_UI_CARD_PREFAB_BUNDLE]?.let { ub ->
                    val (_, uPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, ub.name, log)
                    val uPatched = UnityFsBundle.patchAutocardUiPrefabsToStatic(uPristine, staticLegendaryCards)
                    val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, uPatched)
                    bUpds[ub.name] = Triple(nh, nc, ns)
                    val prev = prevCardBundles[ub.name]
                    activeBundleRecs[ub.name] = ModeBundleRecord(
                        ModesTables.DEFAULT_PKG, ub.name,
                        prev?.origFhash ?: ub.fhash, prev?.origFcrc ?: ub.fcrc, prev?.origFsize ?: ub.fsize,
                        nh, nc, ns,
                    )
                }
                lm.parsed.bundleByName[ModesTables.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE]?.let { sb ->
                    val (_, sPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, sb.name, log)
                    val sPatched = UnityFsBundle.patchAutocardScenePrefabsToStatic(sPristine, staticLegendaryCards.keys)
                    val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, sPatched)
                    bUpds[sb.name] = Triple(nh, nc, ns)
                    val prev = prevCardBundles[sb.name]
                    activeBundleRecs[sb.name] = ModeBundleRecord(
                        ModesTables.DEFAULT_PKG, sb.name,
                        prev?.origFhash ?: sb.fhash, prev?.origFcrc ?: sb.fcrc, prev?.origFsize ?: sb.fsize,
                        nh, nc, ns,
                    )
                }
            }

            // Epic foil material remap
            if (matBundle != null && foilKeyMap.isNotEmpty()) {
                val (_, mPristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, matBundle.name, log)
                val mPatched = UnityFsBundle.remapContainerKeysInBundle(mPristine, foilKeyMap)
                val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, mPatched)
                bUpds[matBundle.name] = Triple(nh, nc, ns)
                val prev = prevCardBundles[matBundle.name]
                activeBundleRecs[matBundle.name] = ModeBundleRecord(
                    ModesTables.DEFAULT_PKG, matBundle.name,
                    prev?.origFhash ?: matBundle.fhash, prev?.origFcrc ?: matBundle.fcrc, prev?.origFsize ?: matBundle.fsize,
                    nh, nc, ns,
                )
            }

            // Restore any previously touched card bundle that no longer has active edits
            for ((oldBn, oldRec) in prevCardBundles) {
                if (oldBn !in activeBundleRecs) {
                    bUpds[oldBn] = Triple(oldRec.origFhash, oldRec.origFcrc, oldRec.origFsize)
                }
            }

            if (bUpds.isNotEmpty() || depUpds.isNotEmpty()) {
                skinEngine.commitManifestRebuilt(lm, bundleUpdates = bUpds, assetDependUpdates = depUpds)
            }
            val bundleList = activeBundleRecs.values.toList()
            saveActiveModes(list.map { if (it.kind == "ac_card") it.copy(bundles = bundleList) else it })
            log("[群星牌卡面] 已更新 ${recs.size} 张卡面（共 ${bundleList.size} 个包）")
        } finally {
            toRecycle.forEach { it.recycle() }
        }
    }

    fun swapAutocardRole(
        targetId: String,
        targetName: String,
        sourceId: String,
        sourceName: String,
        syncCard: Boolean = true,
        syncHead: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        require(targetId != sourceId) { "目标与来源英雄不能相同" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val tBn = ModesTables.roleSpineBundle(targetId)
        val sBn = ModesTables.roleSpineBundle(sourceId)
        val tB = lm.parsed.bundleByName[tBn] ?: throw IllegalStateException("未找到目标英雄 Spine 包: $tBn")
        val sB = lm.parsed.bundleByName[sBn] ?: throw IllegalStateException("未找到来源英雄 Spine 包: $sBn")

        readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, tBn, log) // ensure backup
        val (_, sBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, sBn, log)
        val tAssets = lm.parsed.assetRecords.filter { it.bundleId == tB.index }
        val tAtlas = tAssets.firstOrNull { it.assetPath.lowercase().endsWith("_atlas.asset") }?.assetPath
            ?: throw IllegalStateException("英雄包缺少 _atlas.asset")
        val tSkel = tAssets.firstOrNull { it.assetPath.lowercase().endsWith("_skeletondata.asset") }?.assetPath
            ?: throw IllegalStateException("英雄包缺少 _skeletondata.asset")

        val retargeted = UnityFsBundle.retargetSpineBundleBytes(sBytes, tBn, tAtlas, tSkel)
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, retargeted)
        val sDeps = lm.parsed.assetRecords.filter { it.bundleId == sB.index }.flatMap { it.dependIds.toList() }.distinct().toIntArray()
        skinEngine.commitManifestRebuilt(
            lm,
            bundleUpdates = mapOf(tBn to Triple(nh, nc, ns)),
            assetDependUpdates = tAssets.associate { it.assetPath to sDeps },
        )

        val prevOrig = loadActiveModes().flatMap { it.bundles }.firstOrNull { it.bundleName == tBn }
        val mb = ModeBundleRecord(
            ModesTables.DEFAULT_PKG, tBn,
            prevOrig?.origFhash ?: tB.fhash, prevOrig?.origFcrc ?: tB.fcrc, prevOrig?.origFsize ?: tB.fsize,
            nh, nc, ns,
        )
        upsertModeRecord(
            ActiveModeRecord(
                id = "ac_role::$targetId",
                domain = "autocard",
                kind = "ac_role",
                targetKey = targetId,
                label = "群星牌英雄：$targetName",
                detail = "→ $sourceName" + if (syncCard || syncHead) "（含立绘/头像）" else "",
                paramsJson = JSONObject().apply {
                    put("targetId", targetId); put("sourceId", sourceId)
                    put("syncCard", syncCard); put("syncHead", syncHead)
                }.toString(),
                bundles = listOf(mb),
                timestamp = nowStr(),
            )
        )
        if (syncCard || syncHead) {
            reconcileRoleMediaBundles(log)
        }
        clearPreviewCache()
        "已将英雄「$targetName」替换为「$sourceName」"
    }

    fun injectAutocardRoleImage(
        roleId: String,
        roleName: String,
        isHead: Boolean,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val kind = if (isHead) "ac_role_head" else "ac_role_card"
        val f = saveCustomPngFile("${kind}_$roleId", bitmap)
        upsertModeRecord(
            ActiveModeRecord(
                id = "$kind::$roleId",
                domain = "autocard",
                kind = kind,
                targetKey = roleId,
                label = "英雄${if (isHead) "头像" else "卡面"}：$roleName",
                detail = "自定义图片",
                paramsJson = JSONObject().apply {
                    put("roleId", roleId); put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileRoleMediaBundles(log)
        clearPreviewCache()
        "已替换英雄「$roleName」的${if (isHead) "头像" else "卡面"}"
    }

    private fun reconcileRoleMediaBundles(log: (String) -> Unit) {
        val list = loadActiveModes()
        val roleSwaps = list.filter { it.kind == "ac_role" }
        val cardCustoms = list.filter { it.kind == "ac_role_card" }
        val headCustoms = list.filter { it.kind == "ac_role_head" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val bUpds = LinkedHashMap<String, Triple<String, String, Long>>()
        val newMediaRecs = LinkedHashMap<String, ModeBundleRecord>()
        val toRecycle = ArrayList<Bitmap>()

        fun processShared(bn: String, texPrefix: String, syncFlagKey: String, customRecs: List<ActiveModeRecord>) {
            val b = lm.parsed.bundleByName[bn] ?: return
            val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.bundleName == bn }
            val activeSwaps = roleSwaps.filter { JSONObject(it.paramsJson).optBoolean(syncFlagKey, true) }
            if (activeSwaps.isEmpty() && customRecs.isEmpty()) {
                if (existingOrig != null) bUpds[bn] = Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)
                return
            }
            val (_, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bn, log)
            val unpacked = UnityFsBundle.unpack(pristine)
            val rawSwaps = LinkedHashMap<String, UnityFsBundle.RawTextureEntry>()
            for (r in activeSwaps) {
                val p = JSONObject(r.paramsJson)
                try {
                    rawSwaps["${texPrefix}_${p.getString("targetId")}"] =
                        UnityFsBundle.extractTextureRawEntry(unpacked, "${texPrefix}_${p.getString("sourceId")}")
                } catch (_: Throwable) {}
            }
            val customs = LinkedHashMap<String, UnityFsBundle.CustomTextureSpec>()
            for (r in customRecs) {
                val f = File(JSONObject(r.paramsJson).optString("pngPath", ""))
                if (f.isFile) {
                    val bmp = BitmapFactory.decodeFile(f.absolutePath) ?: continue
                    toRecycle.add(bmp)
                    val tname = "${texPrefix}_${r.targetKey}"
                    customs[tname] = UnityFsBundle.CustomTextureSpec(bmp, 0, 0, fitMode = "cover")
                    rawSwaps.remove(tname)
                }
            }
            val patched = UnityFsBundle.patchTexturesInBundle(pristine, rawSwaps, customs)
            val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
            bUpds[bn] = Triple(nh, nc, ns)
            newMediaRecs[bn] = ModeBundleRecord(
                ModesTables.DEFAULT_PKG, bn,
                existingOrig?.origFhash ?: b.fhash, existingOrig?.origFcrc ?: b.fcrc, existingOrig?.origFsize ?: b.fsize,
                nh, nc, ns,
            )
        }

        try {
            processShared(ModesTables.AUTOCARD_ROLE_CARD_BUNDLE, "role", "syncCard", cardCustoms)
            processShared(ModesTables.AUTOCARD_ROLE_HEAD_BUNDLE, "head", "syncHead", headCustoms)
            if (bUpds.isNotEmpty()) skinEngine.commitManifestRebuilt(lm, bundleUpdates = bUpds)
            saveActiveModes(
                list.map { r ->
                    when (r.kind) {
                        "ac_role_card" -> r.copy(bundles = listOfNotNull(newMediaRecs[ModesTables.AUTOCARD_ROLE_CARD_BUNDLE]))
                        "ac_role_head" -> r.copy(bundles = listOfNotNull(newMediaRecs[ModesTables.AUTOCARD_ROLE_HEAD_BUNDLE]))
                        "ac_role" -> {
                            val ownSpine = r.bundles.filter { it.bundleName.startsWith("art_autocard_spine_roles_") }
                            r.copy(bundles = ownSpine + newMediaRecs.values)
                        }
                        else -> r
                    }
                }
            )
        } finally {
            toRecycle.forEach { it.recycle() }
        }
    }

    // ------------------------------------------------------------------
    // 9. Selective Restore, Restore All & Weekly Update Live Check
    // ------------------------------------------------------------------
    fun inspectLiveStatus(): Map<String, Boolean> {
        val list = loadActiveModes()
        if (list.isEmpty()) return emptyMap()
        val manifests = HashMap<String, YooManifest.ParsedManifest>()
        fun getM(pkg: String) = manifests.getOrPut(pkg) { skinEngine.loadManifest(pkg).parsed }
        val out = LinkedHashMap<String, Boolean>()
        for (r in list) {
            var ok = r.bundles.isNotEmpty()
            for (b in r.bundles) {
                val cur = getM(b.pkg).bundleByName[b.bundleName]
                if (cur == null || !cur.fhash.equals(b.newFhash, ignoreCase = true)) {
                    ok = false; break
                }
            }
            out[r.id] = ok
        }
        return out
    }

    fun restoreModeRecord(recordId: String, log: (String) -> Unit = {}): String = synchronized(lock) {
        val list = loadActiveModes()
        val target = list.firstOrNull { it.id == recordId } ?: return "未找到记录"
        list.removeAll { it.id == recordId }
        saveActiveModes(list)

        when (target.kind) {
            "sumo_tuanzi", "ac_role" -> {
                val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                val bUpds = LinkedHashMap<String, Triple<String, String, Long>>()
                for (b in target.bundles) {
                    if (b.pkg == ModesTables.DEFAULT_PKG && !b.isVirtual && b.origFhash.isNotEmpty() &&
                        (b.bundleName.startsWith("art_ui_tuanzi_") || b.bundleName.startsWith("art_autocard_spine_roles_"))
                    ) {
                        bUpds[b.bundleName] = Triple(b.origFhash, b.origFcrc, b.origFsize)
                    }
                }
                if (bUpds.isNotEmpty()) skinEngine.commitManifestRebuilt(lm, bundleUpdates = bUpds)
                if (target.kind == "ac_role") reconcileRoleMediaBundles(log)
            }
            "sumo_portrait" -> reconcileSumoPortraitBundle(log)
            "sumo_diy" -> {
                reconcileSumoMasterAndConfig(log)
                cachedMasterFhash = ""; cachedMasterBundle = null; cachedMasterMeta = null
            }
            "sumo_dialogues" -> reconcileConfigPackage(log)
            "ac_scene" -> reconcileAutocardScenes(log)
            "ac_player", "lh_diy", "lh_ui" -> {
                // Remove any virtual CV bundle created exclusively by this DIY record
                val virtBundles = target.bundles.filter { it.isVirtual }
                if (virtBundles.isNotEmpty()) {
                    val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                    skinEngine.commitManifestRebuilt(
                        lm,
                        bundleUpdates = emptyMap(),
                        removeAssetPathsLower = virtBundles.flatMap { it.addedAssets }.map { it.lowercase() }.toSet(),
                        removeBundleNames = virtBundles.map { it.bundleName }.toSet(),
                    )
                }
                // Restore any non-virtual meta/share bundles owned by this DIY
                val lm2 = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                val restoreExtra = LinkedHashMap<String, Triple<String, String, Long>>()
                for (b in target.bundles) {
                    if (!b.isVirtual && b.pkg == ModesTables.DEFAULT_PKG &&
                        b.bundleName != ModesTables.AUTOCARD_LITTLEHERO_BUNDLE &&
                        b.bundleName != ModesTables.AUTOCARD_MINIPET_BUNDLE &&
                        b.origFhash.isNotEmpty()
                    ) {
                        restoreExtra[b.bundleName] = Triple(b.origFhash, b.origFcrc, b.origFsize)
                    }
                }
                if (restoreExtra.isNotEmpty()) skinEngine.commitManifestRebuilt(lm2, bundleUpdates = restoreExtra)
                reconcileLittleHeroAndUiBundles(log)
                reconcileConfigPackage(log)
            }
            "ac_card" -> reconcileAutocardCards(log)
            "ac_role_card", "ac_role_head" -> reconcileRoleMediaBundles(log)
            "lh_video" -> reconcileAutocardVideoBundle(log)
            "lh_audio" -> {
                val bn = JSONObject(target.paramsJson).optString("bundleName", "")
                if (bn.isNotEmpty()) reconcileAudioBundle(bn, log)
            }
            "style_mintmark_rarity", "style_dynamic_bind" -> reconcileConfigPackage(log)
            "style_namecard_img" -> {
                val cardBn = "art_ui_namecard_cardbg_${target.targetKey}"
                val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                val bUpds = LinkedHashMap<String, Triple<String, String, Long>>()
                target.bundles.firstOrNull { it.bundleName == cardBn && it.origFhash.isNotEmpty() }?.let { ob ->
                    bUpds[ob.bundleName] = Triple(ob.origFhash, ob.origFcrc, ob.origFsize)
                }
                if (bUpds.isNotEmpty()) skinEngine.commitManifestRebuilt(lm, bundleUpdates = bUpds)
                reconcileStyleAtlasBundle(StyleTables.NAMECARD_SMALL_BUNDLE, log)
            }
            "style_atlas_img" -> {
                val bn = JSONObject(target.paramsJson).optString("bundleName", "")
                if (bn.isNotEmpty()) reconcileStyleAtlasBundle(bn, log)
            }
            "style_battle_scene", "style_bgm", "style_battle_result", "style_video" -> {
                val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                val bUpds = LinkedHashMap<String, Triple<String, String, Long>>()
                for (b in target.bundles) {
                    if (b.pkg == ModesTables.DEFAULT_PKG && b.origFhash.isNotEmpty()) {
                        val cur = lm.parsed.bundleByName[b.bundleName]
                        // Guard: if an official weekly update already replaced this bundle with a newer official hash
                        // (neither matching our patched newFhash nor our old origFhash), keep the newer official bundle!
                        if (cur != null && !cur.fhash.equals(b.newFhash, ignoreCase = true) &&
                            !cur.fhash.equals(b.origFhash, ignoreCase = true)
                        ) {
                            log("[安全保护] ${b.bundleName} 已被官服最新更新覆盖，已保留当前最新官版并清理旧记录")
                            continue
                        }
                        bUpds[b.bundleName] = Triple(b.origFhash, b.origFcrc, b.origFsize)
                    }
                }
                if (bUpds.isNotEmpty()) skinEngine.commitManifestRebuilt(lm, bundleUpdates = bUpds)
            }
            "style_pet_entrance_voice" -> {
                val lm = skinEngine.loadManifest(AndroidSkinEngine.PET_PKG)
                val bUpds = LinkedHashMap<String, Triple<String, String, Long>>()
                for (b in target.bundles) {
                    if (b.pkg == AndroidSkinEngine.PET_PKG && b.origFhash.isNotEmpty()) {
                        bUpds[b.bundleName] = Triple(b.origFhash, b.origFcrc, b.origFsize)
                    }
                }
                if (bUpds.isNotEmpty()) skinEngine.commitManifestRebuilt(lm, bundleUpdates = bUpds)
            }
            "style_signboard_voice", "style_pet_skill_voice" -> {
                val virtBundles = target.bundles.filter { it.isVirtual && it.pkg == ModesTables.DEFAULT_PKG }
                if (virtBundles.isNotEmpty()) {
                    val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                    skinEngine.commitManifestRebuilt(
                        lm,
                        bundleUpdates = emptyMap(),
                        removeAssetPathsLower = virtBundles.flatMap { it.addedAssets }.map { it.lowercase() }.toSet(),
                        removeBundleNames = virtBundles.map { it.bundleName }.toSet(),
                    )
                }
                reconcileConfigPackage(log)
            }
            "style_lobby_bg" -> {
                reconcileLobbyBgBundle(log)
                val syncedBgm = JSONObject(target.paramsJson).optString("syncedBgmBundle", "")
                if (syncedBgm.isNotEmpty()) {
                    val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                    val ob = target.bundles.firstOrNull { it.bundleName == syncedBgm && it.origFhash.isNotEmpty() }
                    if (ob != null) {
                        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(ob.bundleName to Triple(ob.origFhash, ob.origFcrc, ob.origFsize)))
                    }
                }
            }
        }
        clearPreviewCache()
        log("[模式还原] 已撤销：${target.label}")
        "已还原：${target.label}"
    }

    // ------------------------------------------------------------------
    // 10. Android v1.7.0 Style, Mintmark, Profile Dynamic Spine, Battle Scene & Lobby/BGM Engine
    // ------------------------------------------------------------------
    data class MintmarkUiItem(
        val id: Int,
        val name: String,
        val effect: String,
        val typeLabel: String,
        val rarity: Int,
        val sameNameIds: List<Int>,
        val iconBundle: String = "",
        val rarityModified: Boolean = false,
        val iconModified: Boolean = false,
    ) {
        val modified: Boolean get() = rarityModified || iconModified
    }

    data class ProfileUiItem(
        val category: String, // namecard | avatar_head | avatar_frame | emoji
        val iconId: String,
        val name: String,
        val desc: String,
        val origSpine: String,
        val boundDynamicSpine: String,
        val imgModified: Boolean,
        val cached: Boolean,
    ) {
        val modified: Boolean get() = boundDynamicSpine.isNotEmpty() || imgModified
    }

    data class LobbyBgmUiItem(
        val bundleName: String,
        val title: String,
        val scene: String,
        val cached: Boolean,
        val modified: Boolean,
    )

    data class StyleStudioSnapshot(
        val mintmarks: List<MintmarkUiItem>,
        val namecards: List<ProfileUiItem>,
        val avatarHeads: List<ProfileUiItem>,
        val avatarFrames: List<ProfileUiItem>,
        val emojis: List<ProfileUiItem>,
        val lobbyBgs: List<Pair<StyleTables.LobbyBgSlot, String>>, // slot -> active detail or ""
        val bgms: List<LobbyBgmUiItem>,
        val battleSceneDetail: String,
    )

    private fun bitmapToRgbaImage(bitmap: Bitmap): StyleBundlePatcher.RgbaImage {
        val safe = if (bitmap.config == Bitmap.Config.ARGB_8888 && bitmap.isPremultiplied) {
            bitmap
        } else {
            bitmap.copy(Bitmap.Config.ARGB_8888, false)
        }
        val rgba = ByteArray(safe.width * safe.height * 4)
        safe.copyPixelsToBuffer(ByteBuffer.wrap(rgba))
        // Android ARGB_8888 premultiplied -> convert to straight alpha for clean resizing/encoding
        UnityFsBundle.unpremultiplyRgbaInPlace(rgba)
        val res = StyleBundlePatcher.RgbaImage(rgba, safe.width, safe.height)
        if (safe !== bitmap) safe.recycle()
        return res
    }

    private fun rgbaImageToBitmap(img: StyleBundlePatcher.RgbaImage): Bitmap {
        val pre = img.rgba.copyOf()
        UnityFsBundle.premultiplyRgbaInPlace(pre)
        val bmp = Bitmap.createBitmap(img.width, img.height, Bitmap.Config.ARGB_8888)
        bmp.isPremultiplied = true
        bmp.copyPixelsFromBuffer(ByteBuffer.wrap(pre))
        return bmp
    }

    fun loadStyleStudioSnapshot(): StyleStudioSnapshot {
        val tables = loadConfigTextAssets(setOf("mintmark", "profilephoto"))
        val active = loadActiveModes()
        val dm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG).parsed

        // 1) Mintmarks (3,848+) + icon bundle mapping from DefaultPackage manifest
        val mmIconBundleMap = HashMap<Int, String>()
        for ((ap, bid) in dm.assets) {
            val low = ap.lowercase()
            if (low.startsWith(StyleTables.MINTMARK_ICON_PREFIX) && low.endsWith(".png")) {
                val stem = low.substring(StyleTables.MINTMARK_ICON_PREFIX.length, low.length - 4)
                stem.toIntOrNull()?.let { mid ->
                    dm.bundles.getOrNull(bid)?.name?.let { mmIconBundleMap[mid] = it }
                }
            }
        }
        val modMmRarityIds = HashSet<Int>()
        val modMmIconIds = HashSet<Int>()
        for (r in active) {
            if (r.kind == "style_mintmark_rarity") {
                val p = JSONObject(r.paramsJson)
                val arr = p.optJSONArray("ids")
                if (arr != null) {
                    for (i in 0 until arr.length()) modMmRarityIds.add(arr.optInt(i))
                }
                r.targetKey.toIntOrNull()?.let { modMmRarityIds.add(it) }
            } else if (r.kind == "style_atlas_img") {
                val p = JSONObject(r.paramsJson)
                if (p.optString("category") == "mintmark_icon") {
                    p.optString("itemName", r.targetKey).toIntOrNull()?.let { modMmIconIds.add(it) }
                }
            }
        }
        val mmRows = tables.entries.firstOrNull { it.key.equals("mintmark", ignoreCase = true) }?.value?.let {
            runCatching { StyleTables.parseMintmarkBytes(it) }.getOrNull()
        }.orEmpty()
        val sameNameMap = mmRows.groupBy { it.name.trim() }.mapValues { e -> e.value.map { it.id } }
        val mintmarks = mmRows.asReversed().map { r ->
            MintmarkUiItem(
                id = r.id,
                name = r.name,
                effect = r.effect,
                typeLabel = r.typeLabel,
                rarity = r.rarity,
                sameNameIds = sameNameMap[r.name.trim()].orEmpty(),
                iconBundle = mmIconBundleMap[r.id].orEmpty(),
                rarityModified = r.id in modMmRarityIds,
                iconModified = r.id in modMmIconIds,
            )
        }

        // 2) ProfilePhoto metadata (NameCards, Avatar Heads, Avatar Frames, Emojis)
        val ppRecs = tables.entries.firstOrNull { it.key.equals("profilephoto", ignoreCase = true) }?.value?.let {
            runCatching { StyleTables.parseProfilePhotoBytes(it).records }.getOrNull()
        }.orEmpty()
        val ppByCatIcon = HashMap<String, StyleTables.ProfilePhotoRecord>()
        for (rec in ppRecs) {
            val k = "${rec.category}:${rec.icon}"
            if (k !in ppByCatIcon || ppByCatIcon[k]!!.name.isEmpty()) ppByCatIcon[k] = rec
        }

        val dynMap = active.filter { it.kind == "style_dynamic_bind" }.associate {
            val p = JSONObject(it.paramsJson)
            "${p.optString("category")}:${p.optString("iconId")}" to p.optString("spineKey")
        }
        val imgModSet = active.filter { it.kind == "style_namecard_img" || it.kind == "style_atlas_img" }
            .map { "${JSONObject(it.paramsJson).optString("category")}:${it.targetKey}" }.toSet()

        val localHashes = skinEngine.listAllLocallyAvailableHashes(ModesTables.DEFAULT_PKG)
        fun isBundleCached(bn: String): Boolean {
            val b = dm.bundleByName[bn] ?: return false
            return b.fhash in localHashes
        }

        // Namecards discovered from manifest art_ui_namecard_cardbg_*
        val ncRegex = Regex("^art_ui_namecard_cardbg_(\\d+)$", RegexOption.IGNORE_CASE)
        val namecards = dm.bundles.mapNotNull { b ->
            val m = ncRegex.matchEntire(b.name) ?: return@mapNotNull null
            val cid = m.groupValues[1]
            val meta = ppByCatIcon["namecard:$cid"]
            ProfileUiItem(
                category = "namecard",
                iconId = cid,
                name = meta?.name?.takeIf { it.isNotEmpty() } ?: "个人名片 #$cid",
                desc = meta?.desc.orEmpty(),
                origSpine = meta?.s3.orEmpty(),
                boundDynamicSpine = dynMap["namecard:$cid"].orEmpty(),
                imgModified = "namecard:$cid" in imgModSet,
                cached = b.fhash in localHashes,
            )
        }.sortedBy { it.iconId.toIntOrNull() ?: 999999 }

        fun buildFromMeta(cat: String, bundleName: String, fallbackPrefix: String): List<ProfileUiItem> {
            val cached = isBundleCached(bundleName)
            return ppRecs.filter { it.category == cat }
                .distinctBy { it.icon.toString() }
                .sortedBy { it.icon }
                .map { rec ->
                    val cid = rec.icon.toString()
                    ProfileUiItem(
                        category = cat,
                        iconId = cid,
                        name = rec.name.takeIf { it.isNotEmpty() } ?: "$fallbackPrefix #$cid",
                        desc = rec.desc,
                        origSpine = rec.s3,
                        boundDynamicSpine = dynMap["$cat:$cid"].orEmpty(),
                        imgModified = "$cat:$cid" in imgModSet,
                        cached = cached,
                    )
                }
        }

        val heads = buildFromMeta("avatar_head", StyleTables.AVATAR_HEAD_BUNDLE, "头像")
        val frames = buildFromMeta("avatar_frame", StyleTables.AVATAR_FRAME_BUNDLE, "头像框")
        // Emojis: 24 classic (1_1..1_24) + all profilephoto event emojis
        val emoCached = isBundleCached(StyleTables.EXPRESSION_BUNDLE)
        val classicEmojis = (1..24).map { idx ->
            val cid = "1_$idx"
            ProfileUiItem(
                category = "emoji",
                iconId = cid,
                name = "经典表情 #$idx",
                desc = "游戏默认基础表情",
                origSpine = "",
                boundDynamicSpine = dynMap["emoji:$cid"].orEmpty(),
                imgModified = "emoji:$cid" in imgModSet,
                cached = emoCached,
            )
        }
        val eventEmojis = buildFromMeta("emoji", StyleTables.EXPRESSION_BUNDLE, "表情")
        val emojis = classicEmojis + eventEmojis

        // 3) Lobby 3 Dynamic BGs & BGMs
        val lobbyActiveBySlot = active.filter { it.kind == "style_lobby_bg" }.associate { it.targetKey to it.detail }
        val lobbyBgs = StyleTables.LOBBY_BG_SLOTS.map { sl -> sl to (lobbyActiveBySlot[sl.id] ?: "") }

        val modBgmSet = active.filter { it.kind == "style_bgm" }.map { it.targetKey }.toSet()
        val featuredByBn = StyleTables.FEATURED_BGMS.associateBy { it.bundleName }
        val bgmList = ArrayList<LobbyBgmUiItem>()
        for (f in StyleTables.FEATURED_BGMS) {
            if (dm.bundleByName.containsKey(f.bundleName)) {
                bgmList.add(LobbyBgmUiItem(f.bundleName, f.title, f.scene, isBundleCached(f.bundleName), f.bundleName in modBgmSet))
            }
        }
        for (b in dm.bundles) {
            if (b.name.startsWith("game_audios_bgm_") && !featuredByBn.containsKey(b.name)) {
                val short = b.name.removePrefix("game_audios_bgm_")
                bgmList.add(
                    LobbyBgmUiItem(
                        bundleName = b.name,
                        title = short,
                        scene = "其他 BGM",
                        cached = b.fhash in localHashes,
                        modified = b.name in modBgmSet,
                    )
                )
            }
        }

        val battleSceneDetail = active.firstOrNull { it.kind == "style_battle_scene" }?.detail.orEmpty()

        return StyleStudioSnapshot(
            mintmarks = mintmarks,
            namecards = namecards,
            avatarHeads = heads,
            avatarFrames = frames,
            emojis = emojis,
            lobbyBgs = lobbyBgs,
            bgms = bgmList,
            battleSceneDetail = battleSceneDetail,
        )
    }

    fun getStylePreviewBitmap(kind: String, itemId: String): Bitmap? {
        val key = "style:$kind:$itemId"
        previewCache.get(key)?.takeIf { !it.isRecycled }?.let { return it }
        return try {
            val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
            val (bn, itemName) = when (kind) {
                "namecard" -> StyleTables.NAMECARD_SMALL_BUNDLE to itemId
                "avatar_head" -> StyleTables.AVATAR_HEAD_BUNDLE to itemId
                "avatar_frame" -> StyleTables.AVATAR_FRAME_BUNDLE to itemId
                "emoji" -> StyleTables.EXPRESSION_BUNDLE to itemId
                "lobby_bg" -> StyleTables.LOBBY_THUMB_BUNDLE to (StyleTables.LOBBY_BG_SLOTS.firstOrNull { it.id == itemId }?.thumbItem ?: "0")
                "battle_scene" -> StyleTables.BATTLE_ENV_TEX_BUNDLE to "beijing_02"
                "mintmark_frame" -> StyleTables.COMMON_UI_BUNDLE to itemId
                "mintmark" -> {
                    val targetPath = "${StyleTables.MINTMARK_ICON_PREFIX}${itemId.lowercase()}.png"
                    val hit = lm.parsed.findAsset(targetPath) ?: return null
                    hit.second.name to itemId
                }
                else -> return null
            }
            val b = lm.parsed.bundleByName[bn] ?: return null
            loadDiskThumb(key, b.fhash)?.let { diskBmp ->
                previewCache.put(key, diskBmp)
                return diskBmp
            }
            val raw = readBundleBytesCached(ModesTables.DEFAULT_PKG, b, allowCdnPull = false) ?: return null
            val rgba = StyleBundlePatcher.extractSpriteOrTextureRgba(raw, itemName)
            val maxDim = if (kind == "battle_scene" || kind == "lobby_bg") 480 else 200
            val scaled = if (rgba.width > maxDim || rgba.height > maxDim) {
                val sc = maxDim.toDouble() / maxOf(rgba.width, rgba.height)
                StyleBundlePatcher.resizeRgba(rgba, (rgba.width * sc).toInt().coerceAtLeast(1), (rgba.height * sc).toInt().coerceAtLeast(1), "stretch")
            } else {
                rgba
            }
            val bmp = rgbaImageToBitmap(scaled)
            previewCache.put(key, bmp)
            saveDiskThumb(key, b.fhash, bmp)
            bmp
        } catch (_: Throwable) {
            null
        }
    }

    fun setMintmarkRarity(
        markId: Int,
        markName: String,
        targetRarity: Int,
        sameNameIds: List<Int>,
        syncSameName: Boolean,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val ids = if (syncSameName && sameNameIds.size > 1) sameNameIds.distinct() else listOf(markId)
        val tierLbl = StyleTables.RARITY_BY_VALUE[targetRarity]?.shortLabel ?: "${targetRarity}档"
        val recId = if (ids.size > 1) "style_mm_name::${markName.trim()}" else "style_mm::$markId"
        upsertModeRecord(
            ActiveModeRecord(
                id = recId,
                domain = "style",
                kind = "style_mintmark_rarity",
                targetKey = markId.toString(),
                label = "刻印品质：$markName",
                detail = "→ $tierLbl" + if (ids.size > 1) "（同步 ${ids.size} 个同名 ID）" else " (#$markId)",
                paramsJson = JSONObject().apply {
                    put("rarity", targetRarity)
                    put("ids", JSONArray(ids))
                    put("name", markName)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileConfigPackage(log)
        log("[刻印品质] 已将「$markName」(${ids.size} 个 ID) 品质改写为 $tierLbl")
        "已将「$markName」改为 $tierLbl"
    }

    /**
     * Replace one mintmark icon (or all same-name sibling IDs) with a custom 128x128 cropped Bitmap.
     */
    fun replaceMintmarkIcon(
        markId: Int,
        markName: String,
        sameNameIds: List<Int>,
        syncSameName: Boolean,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val ids = if (syncSameName && sameNameIds.size > 1) sameNameIds.distinct() else listOf(markId)
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val idToBundle = HashMap<Int, String>()
        for ((ap, bid) in lm.parsed.assets) {
            val low = ap.lowercase()
            if (low.startsWith(StyleTables.MINTMARK_ICON_PREFIX) && low.endsWith(".png")) {
                val stem = low.substring(StyleTables.MINTMARK_ICON_PREFIX.length, low.length - 4)
                stem.toIntOrNull()?.let { mid ->
                    if (mid in ids) lm.parsed.bundles.getOrNull(bid)?.name?.let { idToBundle[mid] = it }
                }
            }
        }
        if (idToBundle.isEmpty()) throw IllegalStateException("未在 DefaultPackage 中找到刻印 #$markId 的图标资源包")
        val f = saveCustomPngFile("style_mm_icon_$markId", bitmap)
        val touchedBundles = LinkedHashSet<String>()
        for (mid in ids) {
            val bn = idToBundle[mid] ?: continue
            touchedBundles.add(bn)
            upsertModeRecord(
                ActiveModeRecord(
                    id = "style_img::mintmark_icon::$mid",
                    domain = "style",
                    kind = "style_atlas_img",
                    targetKey = mid.toString(),
                    label = "刻印贴图：$markName (#$mid)",
                    detail = "自定义刻印图标",
                    paramsJson = JSONObject().apply {
                        put("category", "mintmark_icon")
                        put("bundleName", bn)
                        put("itemName", mid.toString())
                        put("pngPath", f.absolutePath)
                    }.toString(),
                    bundles = emptyList(),
                    timestamp = nowStr(),
                )
            )
        }
        for (bn in touchedBundles) {
            reconcileStyleAtlasBundle(bn, log)
        }
        clearPreviewCache()
        log("[刻印贴图] 已替换「$markName」(${touchedBundles.size} 个资源包，${idToBundle.size} 个 ID)")
        "已替换「$markName」刻印贴图" + if (idToBundle.size > 1) "（同步 ${idToBundle.size} 个同名 ID）" else ""
    }

    /**
     * Swap one mintmark's icon to another official mintmark's icon (supports cross-bundle & same-name sync!).
     */
    fun swapMintmarkIconOfficial(
        targetId: Int,
        targetName: String,
        targetSameNameIds: List<Int>,
        syncSameName: Boolean,
        sourceId: Int,
        sourceName: String,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val srcPath = "${StyleTables.MINTMARK_ICON_PREFIX}$sourceId.png"
        val srcBid = lm.parsed.assets.firstOrNull { it.first.equals(srcPath, ignoreCase = true) }?.second
            ?: throw IllegalStateException("未找到源刻印 #$sourceId 的图标包")
        val srcBn = lm.parsed.bundles.getOrNull(srcBid)?.name
            ?: throw IllegalStateException("源刻印图标包无效")
        val (_, srcBundleBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, srcBn, log)
        val srcRgba = StyleBundlePatcher.extractSpriteOrTextureRgba(srcBundleBytes, sourceId.toString())
        val srcBmp = rgbaImageToBitmap(srcRgba)
        try {
            val msg = replaceMintmarkIcon(targetId, targetName, targetSameNameIds, syncSameName, srcBmp, log)
            // Annotate detail with official swap source name
            val ids = if (syncSameName && targetSameNameIds.size > 1) targetSameNameIds.distinct() else listOf(targetId)
            val idSet = ids.map { "style_img::mintmark_icon::$it" }.toSet()
            saveActiveModes(
                loadActiveModes().map { r ->
                    if (r.id in idSet) r.copy(detail = "🔄 官方互换 ← $sourceName (#$sourceId)") else r
                }
            )
            msg.replace("已替换", "已互换") + " ← $sourceName"
        } finally {
            if (!srcBmp.isRecycled) srcBmp.recycle()
        }
    }

    /**
     * Replace one of the 7 mintmark quality frames (`rarity_item_0..6`) in `art_ui_common`.
     */
    fun replaceMintmarkQualityFrame(
        spriteName: String,
        label: String,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val f = saveCustomPngFile("style_mm_frame_$spriteName", bitmap)
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_img::mintmark_frame::$spriteName",
                domain = "style",
                kind = "style_atlas_img",
                targetKey = spriteName,
                label = "刻印品质底框：$label",
                detail = "自定义品质底框",
                paramsJson = JSONObject().apply {
                    put("category", "mintmark_frame")
                    put("bundleName", StyleTables.COMMON_UI_BUNDLE)
                    put("itemName", spriteName)
                    put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileStyleAtlasBundle(StyleTables.COMMON_UI_BUNDLE, log)
        clearPreviewCache()
        log("[刻印底框] 已替换 $label ($spriteName)")
        "已替换「$label」，重启游戏生效！"
    }

    fun bindProfileDynamicSpine(
        category: String,
        iconId: String,
        itemName: String,
        targetSpineKey: String,
        targetSpineLabel: String,
        syncCover: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val catLabel = when (category) {
            "namecard" -> "动态名片"
            "avatar_head" -> "动态头像"
            "avatar_frame" -> "动态头像框"
            "emoji" -> "动态表情"
            else -> "动态装扮"
        }
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_dyn::$category::$iconId",
                domain = "style",
                kind = "style_dynamic_bind",
                targetKey = iconId,
                label = "$catLabel：$itemName",
                detail = "✨ 升动态 → $targetSpineLabel",
                paramsJson = JSONObject().apply {
                    put("category", category)
                    put("iconId", iconId)
                    put("spineKey", targetSpineKey)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileConfigPackage(log)

        // Sync static selector thumbnail/cover (e.g. expression picker bar, namecard/avatar/frame list)
        // so both the picker bar AND the sent/displayed dynamic Spine match!
        val srcIcon = StyleTables.OFFICIAL_DYNAMIC_SPINES
            .firstOrNull { it.category == category && it.spineKey == targetSpineKey }
            ?.sourceIconId
            .orEmpty()
        var syncedCover = false
        if (syncCover && srcIcon.isNotEmpty() && srcIcon != iconId) {
            try {
                val lmDef = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                val srcRgba = when (category) {
                    "namecard" -> {
                        val (_, cardBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lmDef, "art_ui_namecard_cardbg_$srcIcon", log)
                        StyleBundlePatcher.extractSpriteOrTextureRgba(cardBytes, srcIcon)
                    }
                    "avatar_head" -> {
                        val (_, bytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lmDef, StyleTables.AVATAR_HEAD_BUNDLE, log)
                        StyleBundlePatcher.extractSpriteOrTextureRgba(bytes, srcIcon)
                    }
                    "avatar_frame" -> {
                        val (_, bytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lmDef, StyleTables.AVATAR_FRAME_BUNDLE, log)
                        StyleBundlePatcher.extractSpriteOrTextureRgba(bytes, srcIcon)
                    }
                    "emoji" -> {
                        val (_, bytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lmDef, StyleTables.EXPRESSION_BUNDLE, log)
                        StyleBundlePatcher.extractSpriteOrTextureRgba(bytes, srcIcon)
                    }
                    else -> null
                }
                if (srcRgba != null) {
                    val srcBmp = rgbaImageToBitmap(srcRgba)
                    try {
                        replaceProfileItemImage(category, iconId, itemName, srcBmp, log)
                        syncedCover = true
                    } finally {
                        if (!srcBmp.isRecycled) srcBmp.recycle()
                    }
                }
            } catch (e: Throwable) {
                log("[动态装扮] 静态选择栏封面同步跳过（动态效果已生效）：${e.message}")
            }
        }

        clearPreviewCache()
        log("[动态装扮] 已将「$itemName」升级为官方动态 Spine：$targetSpineLabel ($targetSpineKey)" + if (syncedCover) "（已同步选择栏图标）" else "")
        "已将「$itemName」升级为「$targetSpineLabel」" + if (syncedCover) "（已同步选择栏图标）！" else "！"
    }

    fun replaceProfileItemImage(
        category: String,
        iconId: String,
        itemName: String,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val f = saveCustomPngFile("style_${category}_$iconId", bitmap)
        if (category == "namecard") {
            val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
            val cardBn = "art_ui_namecard_cardbg_$iconId"
            val existingOrig = loadActiveModes().flatMap { it.bundles }.firstOrNull { it.bundleName == cardBn }
            val (bCard, pristineCard) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, cardBn, log)
            val rgba = bitmapToRgbaImage(bitmap)
            val patchedCard = StyleBundlePatcher.patchSpritesOrTexturesInBundle(
                origBundleBytes = pristineCard,
                customItems = mapOf(iconId to rgba),
                fitMode = "cover",
            )
            val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patchedCard)
            skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(cardBn to Triple(nh, nc, ns)))
            val mbCard = ModeBundleRecord(
                ModesTables.DEFAULT_PKG, cardBn,
                existingOrig?.origFhash ?: bCard.fhash,
                existingOrig?.origFcrc ?: bCard.fcrc,
                existingOrig?.origFsize ?: bCard.fsize,
                nh, nc, ns,
            )
            upsertModeRecord(
                ActiveModeRecord(
                    id = "style_img::namecard::$iconId",
                    domain = "style",
                    kind = "style_namecard_img",
                    targetKey = iconId,
                    label = "名片换图：$itemName",
                    detail = "自定义高清名片（已同步小卡）",
                    paramsJson = JSONObject().apply {
                        put("category", "namecard")
                        put("bundleName", StyleTables.NAMECARD_SMALL_BUNDLE)
                        put("itemName", iconId)
                        put("pngPath", f.absolutePath)
                    }.toString(),
                    bundles = listOf(mbCard),
                    timestamp = nowStr(),
                )
            )
            reconcileStyleAtlasBundle(StyleTables.NAMECARD_SMALL_BUNDLE, log)
        } else {
            val bn = when (category) {
                "avatar_head" -> StyleTables.AVATAR_HEAD_BUNDLE
                "avatar_frame" -> StyleTables.AVATAR_FRAME_BUNDLE
                "emoji" -> StyleTables.EXPRESSION_BUNDLE
                else -> throw IllegalArgumentException("未知装扮类型：$category")
            }
            val catLbl = when (category) {
                "avatar_head" -> "玩家头像"
                "avatar_frame" -> "头像框"
                else -> "游戏表情"
            }
            upsertModeRecord(
                ActiveModeRecord(
                    id = "style_img::$category::$iconId",
                    domain = "style",
                    kind = "style_atlas_img",
                    targetKey = iconId,
                    label = "$catLbl：$itemName",
                    detail = "自定义图片",
                    paramsJson = JSONObject().apply {
                        put("category", category)
                        put("bundleName", bn)
                        put("itemName", iconId)
                        put("pngPath", f.absolutePath)
                    }.toString(),
                    bundles = emptyList(),
                    timestamp = nowStr(),
                )
            )
            reconcileStyleAtlasBundle(bn, log)
        }
        clearPreviewCache()
        log("[装扮换图] 已替换 $category #$iconId ($itemName)")
        "已替换「$itemName」，重启游戏生效！"
    }

    private fun reconcileStyleAtlasBundle(bundleName: String, log: (String) -> Unit) {
        val list = loadActiveModes()
        val matching = list.filter {
            (it.kind == "style_atlas_img" || it.kind == "style_namecard_img") &&
                JSONObject(it.paramsJson).optString("bundleName") == bundleName
        }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val b = lm.parsed.bundleByName[bundleName] ?: return
        val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.bundleName == bundleName }

        if (matching.isEmpty()) {
            if (existingOrig != null) {
                skinEngine.commitManifestRebuilt(
                    lm,
                    bundleUpdates = mapOf(bundleName to Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)),
                )
            }
            return
        }

        val (_, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bundleName, log)
        val customs = LinkedHashMap<String, StyleBundlePatcher.RgbaImage>()
        for (r in matching) {
            val p = JSONObject(r.paramsJson)
            val pngFile = File(p.optString("pngPath", ""))
            if (!pngFile.isFile) continue
            val bmp = BitmapFactory.decodeFile(pngFile.absolutePath) ?: continue
            try {
                customs[p.optString("itemName", r.targetKey)] = bitmapToRgbaImage(bmp)
            } finally {
                bmp.recycle()
            }
        }
        if (customs.isEmpty()) return
        val patched = StyleBundlePatcher.patchSpritesOrTexturesInBundle(
            origBundleBytes = pristine,
            customItems = customs,
            fitMode = "cover",
        )
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(bundleName to Triple(nh, nc, ns)))
        val mb = ModeBundleRecord(
            ModesTables.DEFAULT_PKG, bundleName,
            existingOrig?.origFhash ?: b.fhash,
            existingOrig?.origFcrc ?: b.fcrc,
            existingOrig?.origFsize ?: b.fsize,
            nh, nc, ns,
        )
        saveActiveModes(
            list.map { r ->
                if ((r.kind == "style_atlas_img" || r.kind == "style_namecard_img") &&
                    JSONObject(r.paramsJson).optString("bundleName") == bundleName
                ) {
                    val others = r.bundles.filterNot { it.bundleName == bundleName }
                    r.copy(bundles = others + mb)
                } else r
            }
        )
    }

    fun replaceBattleSceneBg(
        bitmap: Bitmap,
        label: String = "自定义全屏 2D 壁纸",
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val prevBundles = loadActiveModes().filter { it.kind == "style_battle_scene" }.flatMap { it.bundles }
        fun origOf(bn: String) = prevBundles.firstOrNull { it.bundleName == bn }

        log("[对战背景] 读取战斗场景原包并构建 1920×1080 全屏 2D 画布...")
        val (bTex, pTex) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, StyleTables.BATTLE_ENV_TEX_BUNDLE, log)
        val (bMat, pMat) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, StyleTables.BATTLE_ENV_MAT_BUNDLE, log)
        val (bScn, pScn) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, StyleTables.BATTLE_SCENE_BUNDLE, log)

        val rgba = bitmapToRgbaImage(bitmap)
        val newTex = StyleBundlePatcher.patchSpritesOrTexturesInBundle(
            origBundleBytes = pTex,
            customItems = mapOf("beijing_02" to rgba),
            fitMode = "cover",
            overrideTargetSize = 1920 to 1080,
        )
        val newMat = StyleBundlePatcher.patchBattleEnvMaterialToUnlit2D(pMat)
        val newScn = StyleBundlePatcher.patchBattleScenePveTo2DWallpaper(pScn)

        val (nhTex, ncTex, nsTex) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, newTex)
        val (nhMat, ncMat, nsMat) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, newMat)
        val (nhScn, ncScn, nsScn) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, newScn)

        skinEngine.commitManifestRebuilt(
            lm,
            bundleUpdates = mapOf(
                StyleTables.BATTLE_ENV_TEX_BUNDLE to Triple(nhTex, ncTex, nsTex),
                StyleTables.BATTLE_ENV_MAT_BUNDLE to Triple(nhMat, ncMat, nsMat),
                StyleTables.BATTLE_SCENE_BUNDLE to Triple(nhScn, ncScn, nsScn),
            ),
        )

        val f = saveCustomPngFile("style_battle_scene", bitmap)
        val mbs = listOf(
            ModeBundleRecord(
                ModesTables.DEFAULT_PKG, StyleTables.BATTLE_ENV_TEX_BUNDLE,
                origOf(StyleTables.BATTLE_ENV_TEX_BUNDLE)?.origFhash ?: bTex.fhash,
                origOf(StyleTables.BATTLE_ENV_TEX_BUNDLE)?.origFcrc ?: bTex.fcrc,
                origOf(StyleTables.BATTLE_ENV_TEX_BUNDLE)?.origFsize ?: bTex.fsize,
                nhTex, ncTex, nsTex,
            ),
            ModeBundleRecord(
                ModesTables.DEFAULT_PKG, StyleTables.BATTLE_ENV_MAT_BUNDLE,
                origOf(StyleTables.BATTLE_ENV_MAT_BUNDLE)?.origFhash ?: bMat.fhash,
                origOf(StyleTables.BATTLE_ENV_MAT_BUNDLE)?.origFcrc ?: bMat.fcrc,
                origOf(StyleTables.BATTLE_ENV_MAT_BUNDLE)?.origFsize ?: bMat.fsize,
                nhMat, ncMat, nsMat,
            ),
            ModeBundleRecord(
                ModesTables.DEFAULT_PKG, StyleTables.BATTLE_SCENE_BUNDLE,
                origOf(StyleTables.BATTLE_SCENE_BUNDLE)?.origFhash ?: bScn.fhash,
                origOf(StyleTables.BATTLE_SCENE_BUNDLE)?.origFcrc ?: bScn.fcrc,
                origOf(StyleTables.BATTLE_SCENE_BUNDLE)?.origFsize ?: bScn.fsize,
                nhScn, ncScn, nsScn,
            ),
        )
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_battle_scene",
                domain = "style",
                kind = "style_battle_scene",
                targetKey = "Scene_SC_PVE",
                label = "实机对战擂台背景",
                detail = "🖼️ 全屏 2D 壁纸 · $label",
                paramsJson = JSONObject().apply { put("pngPath", f.absolutePath) }.toString(),
                bundles = mbs,
                timestamp = nowStr(),
            )
        )
        clearPreviewCache()
        log("[对战背景] 已写入实机 Scene_SC_PVE 全屏 2D 对战背景！")
        "实机对战背景已替换成功，重启游戏进战斗生效！"
    }

    fun replaceLobbyBgWallpaper(
        slotId: String,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val sl = StyleTables.LOBBY_BG_SLOTS.firstOrNull { it.id == slotId }
            ?: throw IllegalArgumentException("未知主页背景槽位：$slotId")
        val f = saveCustomPngFile("style_lobby_$slotId", bitmap)
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_lobby::$slotId",
                domain = "style",
                kind = "style_lobby_bg",
                targetKey = slotId,
                label = "主页背景：${sl.name}",
                detail = "🖼️ 自定义 1724×798 高清壁纸",
                paramsJson = JSONObject().apply {
                    put("mode", "wallpaper")
                    put("slotId", slotId)
                    put("prefix", sl.prefix)
                    put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileLobbyBgBundle(log)
        clearPreviewCache()
        "已将「${sl.name}」替换为自定义高清壁纸！"
    }

    fun swapLobbyBgOfficial(
        targetSlotId: String,
        sourceSlotId: String,
        syncBgm: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val tSl = StyleTables.LOBBY_BG_SLOTS.firstOrNull { it.id == targetSlotId }
            ?: throw IllegalArgumentException("无效目标槽位")
        val sSl = StyleTables.LOBBY_BG_SLOTS.firstOrNull { it.id == sourceSlotId }
            ?: throw IllegalArgumentException("无效源槽位")
        require(tSl.id != sSl.id) { "目标和源主页背景相同" }

        val extraBundles = ArrayList<ModeBundleRecord>()
        var bgmSynced = false
        if (syncBgm) {
            try {
                val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                val (bt, _) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, tSl.bgmBundle, log)
                val (_, srcBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, sSl.bgmBundle, log)
                val srcUnpacked = UnityFsBundle.unpack(srcBytes)
                val srcRes = srcUnpacked.findNodeBySuffix(".resource")?.data
                if (srcRes != null && srcRes.isNotEmpty()) {
                    val (_, tgtBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, tSl.bgmBundle, log)
                    val tgtUnpacked = UnityFsBundle.unpack(tgtBytes)
                    val tgtRes = tgtUnpacked.findNodeBySuffix(".resource")
                    if (tgtRes != null) {
                        tgtRes.data = srcRes
                        val patchedBgm = UnityFsBundle.pack(tgtUnpacked)
                        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patchedBgm)
                        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(tSl.bgmBundle to Triple(nh, nc, ns)))
                        extraBundles.add(ModeBundleRecord(ModesTables.DEFAULT_PKG, tSl.bgmBundle, bt.fhash, bt.fcrc, bt.fsize, nh, nc, ns))
                        bgmSynced = true
                    }
                }
            } catch (_: Throwable) {}
        }

        upsertModeRecord(
            ActiveModeRecord(
                id = "style_lobby::$targetSlotId",
                domain = "style",
                kind = "style_lobby_bg",
                targetKey = targetSlotId,
                label = "主页背景：${tSl.name}",
                detail = "✨ 切换为「${sSl.name}」" + if (bgmSynced) "（含专属BGM）" else "",
                paramsJson = JSONObject().apply {
                    put("mode", "swap")
                    put("slotId", targetSlotId)
                    put("prefix", tSl.prefix)
                    put("sourcePrefix", sSl.prefix)
                    if (bgmSynced) put("syncedBgmBundle", tSl.bgmBundle)
                }.toString(),
                bundles = extraBundles,
                timestamp = nowStr(),
            )
        )
        reconcileLobbyBgBundle(log)
        clearPreviewCache()
        "已将「${tSl.name}」切换为「${sSl.name}」" + if (bgmSynced) "（并同步专属 BGM）" else ""
    }

    private fun reconcileLobbyBgBundle(log: (String) -> Unit) {
        val list = loadActiveModes()
        val lobbyRecs = list.filter { it.kind == "style_lobby_bg" }
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val b = lm.parsed.bundleByName[StyleTables.LOBBY_SPINE_BUNDLE] ?: return
        val existingOrig = list.flatMap { it.bundles }.firstOrNull { it.bundleName == StyleTables.LOBBY_SPINE_BUNDLE }

        if (lobbyRecs.isEmpty()) {
            if (existingOrig != null) {
                skinEngine.commitManifestRebuilt(
                    lm,
                    bundleUpdates = mapOf(StyleTables.LOBBY_SPINE_BUNDLE to Triple(existingOrig.origFhash, existingOrig.origFcrc, existingOrig.origFsize)),
                )
            }
            return
        }

        val (_, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, StyleTables.LOBBY_SPINE_BUNDLE, log)
        var curBytes = pristine
        for (r in lobbyRecs) {
            val p = JSONObject(r.paramsJson)
            val mode = p.optString("mode", "wallpaper")
            val prefix = p.optString("prefix", "BG1")
            if (mode == "swap") {
                val srcPrefix = p.optString("sourcePrefix", "BG2")
                curBytes = StyleBundlePatcher.swapLobbyBgOfficialInBundle(curBytes, pristine, prefix, srcPrefix)
            } else {
                val pngFile = File(p.optString("pngPath", ""))
                if (!pngFile.isFile) continue
                val bmp = BitmapFactory.decodeFile(pngFile.absolutePath) ?: continue
                try {
                    curBytes = StyleBundlePatcher.patchLobbyBgWallpaperInBundle(
                        curBundleBytes = curBytes,
                        prefix = prefix,
                        slotId = p.optString("slotId", r.targetKey),
                        wallpaper = bitmapToRgbaImage(bmp),
                    )
                } finally {
                    bmp.recycle()
                }
            }
        }
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, curBytes)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(StyleTables.LOBBY_SPINE_BUNDLE to Triple(nh, nc, ns)))
        val mb = ModeBundleRecord(
            ModesTables.DEFAULT_PKG, StyleTables.LOBBY_SPINE_BUNDLE,
            existingOrig?.origFhash ?: b.fhash,
            existingOrig?.origFcrc ?: b.fcrc,
            existingOrig?.origFsize ?: b.fsize,
            nh, nc, ns,
        )
        saveActiveModes(
            list.map { r ->
                if (r.kind == "style_lobby_bg") {
                    val others = r.bundles.filterNot { it.bundleName == StyleTables.LOBBY_SPINE_BUNDLE }
                    r.copy(bundles = others + mb)
                } else r
            }
        )
    }

    fun replaceGameBgmFromUri(
        bundleName: String,
        title: String,
        audioUri: Uri,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        log("[游戏BGM] 正在将本地音频转码为 PCM16 FSB5...")
        val (fsb5, meta) = decodeUriToPcm16Fsb5(audioUri)
        val (ch, sr, dur) = meta
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val existingOrig = loadActiveModes().flatMap { it.bundles }.firstOrNull { it.bundleName == bundleName }
        val (b, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bundleName, log)
        val unpacked = UnityFsBundle.unpack(pristine)
        val sf = UnityFsBundle.parseSerializedFile(unpacked.mainSerializedNode().data)
        val types = UnityTypeTree.parseTypesFromSerializedFile(unpacked.mainSerializedNode().data)
        val clipName = sf.objects.firstOrNull { it.classId == 83 }?.let { o ->
            types.getOrNull(o.typeId)?.rootNode?.let { r ->
                runCatching { UnityTypeTree.readObject(r, sf.objectBytes(o))["m_Name"] as? String }.getOrNull()
            }
        } ?: throw IllegalStateException("BGM 资源包 $bundleName 中未找到 AudioClip")

        val patched = UnityFsBundle.patchAudioClipsInBundle(
            origBundleBytes = pristine,
            clipFsb5Overrides = mapOf(clipName to (fsb5 to Triple(ch, sr, dur))),
        )
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(bundleName to Triple(nh, nc, ns)))
        val mb = ModeBundleRecord(
            ModesTables.DEFAULT_PKG, bundleName,
            existingOrig?.origFhash ?: b.fhash,
            existingOrig?.origFcrc ?: b.fcrc,
            existingOrig?.origFsize ?: b.fsize,
            nh, nc, ns,
        )
        val fsbFile = File(customAssetsDir, "style_bgm_${bundleName.replace(Regex("[^A-Za-z0-9_.-]"), "_")}.fsb5")
        fsbFile.writeBytes(fsb5)
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_bgm::$bundleName",
                domain = "style",
                kind = "style_bgm",
                targetKey = bundleName,
                label = "游戏 BGM：$title",
                detail = "🎵 自定义音乐（${"%.1f".format(dur)}s）",
                paramsJson = JSONObject().apply {
                    put("bundleName", bundleName)
                    put("title", title)
                    put("fsbPath", fsbFile.absolutePath)
                    put("channels", ch)
                    put("sampleRate", sr)
                    put("duration", dur.toDouble())
                }.toString(),
                bundles = listOf(mb),
                timestamp = nowStr(),
            )
        )
        log("[游戏BGM] 已替换 $title (${"%.1f".format(dur)}s)")
        "已替换「$title」(${"%.1f".format(dur)}s)，重启游戏生效！"
    }

    /**
     * Replace a DefaultPackage Unity VideoClip bundle (e.g. `game_videos_welcome_loop` login cover,
     * `game_videos_dianfeng` peak lobby video, or `game_videos_login_loop_5` takeoff transition) with a custom MP4.
     */
    fun replaceGameVideoBundle(
        bundleName: String,
        title: String,
        mp4Uri: Uri,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val mp4Bytes = context.contentResolver.openInputStream(mp4Uri)?.use { it.readBytes() }
            ?: throw IllegalStateException("无法读取所选 MP4 视频文件")
        require(Mp4SpeedPatcher.isValidMp4(mp4Bytes)) { "所选文件不是有效的 H.264 MP4 视频" }
        val savedMp4 = File(customAssetsDir, "style_video_${bundleName.replace(Regex("[^A-Za-z0-9_.-]"), "_")}.mp4")
        savedMp4.writeBytes(mp4Bytes)
        return applyGameVideoFromFile(bundleName, title, savedMp4, speedOnly = 0.0, log = log)
    }

    /**
     * Speed up the login spaceship takeoff transition (`game_videos_login_loop_5`) to 10x so login finishes
     * ~3s faster and avoids Windows/Android pause freeze at the last frame!
     */
    fun applyTakeoffFastSkip(
        speed: Double = 10.0,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val targets = listOf(
            "game_videos_login_loop_2" to "飞船起飞过场 (${speed.toInt()}x)",
            "game_videos_login_loop_4" to "登录白光过场 (${speed.toInt()}x)",
            "game_videos_login_loop_5" to "进大厅跃迁过场 (${speed.toInt()}x)",
        )
        var okCnt = 0
        val skipped = ArrayList<String>()
        for ((bn, label) in targets) {
            try {
                applyGameVideoFromFile(
                    bundleName = bn,
                    title = label,
                    mp4File = null,
                    speedOnly = speed,
                    log = log,
                )
                okCnt++
            } catch (e: Throwable) {
                skipped.add("$bn: ${e.message}")
                log("[起飞加速] 跳过 $bn: ${e.message}")
            }
        }
        if (okCnt == 0) {
            throw IllegalStateException("未能加速登录过场视频：${skipped.joinToString("；")}")
        }
        return "已为 $okCnt 段登录飞船起飞/跃迁过场（Login_Loop_2/4/5）开启 ${speed.toInt()}x 极速跳过（约 7 秒压缩至 0.7 秒）！"
    }

    private fun applyGameVideoFromFile(
        bundleName: String,
        title: String,
        mp4File: File?,
        speedOnly: Double,
        log: (String) -> Unit,
    ): String {
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val (b, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bundleName, log)
        val existingOrig = loadActiveModes().firstOrNull { it.id == "style_video::$bundleName" }
            ?.bundles?.firstOrNull { it.bundleName == bundleName }
        val patchedBytes = if (speedOnly > 0.0) {
            SkillTimelinePatcher.patchVideoBundleSpeed(pristine, speedOnly).bundleBytes
        } else {
            val bytes = mp4File?.takeIf { it.isFile }?.readBytes()
                ?: throw IllegalStateException("自定义 MP4 缓存不存在，请重新选择视频")
            SkillTimelinePatcher.replaceVideoBundleMp4(pristine, bytes).bundleBytes
        }
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patchedBytes)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(bundleName to Triple(nh, nc, ns)))
        val mb = ModeBundleRecord(
            ModesTables.DEFAULT_PKG, bundleName,
            existingOrig?.origFhash ?: b.fhash,
            existingOrig?.origFcrc ?: b.fcrc,
            existingOrig?.origFsize ?: b.fsize,
            nh, nc, ns,
        )
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_video::$bundleName",
                domain = "style",
                kind = "style_video",
                targetKey = bundleName,
                label = "动态视频：$title",
                detail = if (speedOnly > 0.0) "⚡ 极速 ${speedOnly.toInt()}x 跳过" else "🎬 自定义 MP4 (${"%.1f".format(patchedBytes.size / 1048576.0)} MB)",
                paramsJson = JSONObject().apply {
                    put("bundleName", bundleName)
                    put("title", title)
                    put("mp4Path", mp4File?.absolutePath.orEmpty())
                    put("speedOnly", speedOnly)
                }.toString(),
                bundles = listOf(mb),
                timestamp = nowStr(),
            )
        )
        log("[动态视频] 已生效 $title ($bundleName)")
        return "已生效「$title」，重启游戏即可体验！"
    }

    /**
     * Re-apply a single inactive mode/style record cleanly on top of the latest official bundles.
     */
    fun reloadModeRecord(recordId: String, log: (String) -> Unit = {}): String = synchronized(lock) {
        val list = loadActiveModes()
        val r = list.firstOrNull { it.id == recordId } ?: return "未找到记录：$recordId"
        val p = try { JSONObject(r.paramsJson) } catch (_: Throwable) { JSONObject() }
        when (r.kind) {
            "style_mintmark_rarity", "style_dynamic_bind", "sumo_dialogues" -> {
                reconcileConfigPackage(log)
            }
            "sumo_diy" -> {
                reconcileSumoMasterAndConfig(log)
                cachedMasterFhash = ""; cachedMasterBundle = null; cachedMasterMeta = null
            }
            "sumo_portrait" -> reconcileSumoPortraitBundle(log)
            "sumo_tuanzi" -> {
                val tKey = p.optString("targetKey", r.targetKey)
                val sKey = p.optString("sourceKey", "")
                if (sKey.isEmpty()) throw IllegalStateException("缺少源团子参数，请在苏摩页重新换肤")
                swapSumoTuanzi(
                    targetKey = tKey,
                    sourceKey = sKey,
                    targetName = p.optString("targetName", r.label),
                    sourceName = p.optString("sourceName", sKey),
                    syncPortrait = p.optBoolean("syncPortrait", true),
                    log = log,
                )
            }
            "ac_scene" -> reconcileAutocardScenes(log)
            "ac_player", "lh_diy", "lh_ui" -> {
                reconcileLittleHeroAndUiBundles(log)
                reconcileConfigPackage(log)
            }
            "ac_card" -> reconcileAutocardCards(log)
            "ac_role" -> {
                val tId = p.optString("targetId", r.targetKey)
                val sId = p.optString("sourceId", "")
                if (sId.isEmpty()) throw IllegalStateException("缺少源英雄参数，请在群星牌页重新换肤")
                swapAutocardRole(
                    targetId = tId,
                    targetName = r.label.removePrefix("群星牌英雄："),
                    sourceId = sId,
                    sourceName = r.detail.removePrefix("→ ").substringBefore("（"),
                    syncCard = p.optBoolean("syncCard", true),
                    syncHead = p.optBoolean("syncHead", true),
                    log = log,
                )
            }
            "ac_role_card", "ac_role_head" -> reconcileRoleMediaBundles(log)
            "lh_video" -> reconcileAutocardVideoBundle(log)
            "lh_audio" -> {
                val bn = p.optString("bundleName", "")
                if (bn.isNotEmpty()) reconcileAudioBundle(bn, log)
            }
            "style_namecard_img" -> {
                val pngFile = File(p.optString("pngPath", ""))
                if (!pngFile.isFile) throw IllegalStateException("自定义名片缓存图已丢失，请重新选图替换")
                val bmp = BitmapFactory.decodeFile(pngFile.absolutePath)
                    ?: throw IllegalStateException("无法读取名片缓存图")
                try {
                    replaceProfileItemImage("namecard", r.targetKey, r.label.removePrefix("名片换图："), bmp, log)
                } finally {
                    bmp.recycle()
                }
            }
            "style_atlas_img" -> {
                val bn = p.optString("bundleName", "")
                if (bn.isNotEmpty()) reconcileStyleAtlasBundle(bn, log)
            }
            "style_battle_scene" -> {
                val pngFile = File(p.optString("pngPath", ""))
                if (!pngFile.isFile) throw IllegalStateException("自定义对战背景缓存图已丢失，请重新选图替换")
                val bmp = BitmapFactory.decodeFile(pngFile.absolutePath)
                    ?: throw IllegalStateException("无法读取对战背景缓存图")
                try {
                    replaceBattleSceneBg(bmp, r.detail.substringAfter("· ", "自定义壁纸"), log)
                } finally {
                    bmp.recycle()
                }
            }
            "style_lobby_bg" -> {
                if (p.optString("mode") == "swap" && p.optString("syncedBgmBundle").isNotEmpty()) {
                    val srcPrefix = p.optString("sourcePrefix", "")
                    val sSl = StyleTables.LOBBY_BG_SLOTS.firstOrNull { it.prefix.equals(srcPrefix, ignoreCase = true) }
                    if (sSl != null) {
                        swapLobbyBgOfficial(r.targetKey, sSl.id, syncBgm = true, log = log)
                        return "已重施：${r.label}"
                    }
                }
                reconcileLobbyBgBundle(log)
            }
            "style_bgm" -> {
                val bn = p.optString("bundleName", r.targetKey)
                val fsbFile = File(p.optString("fsbPath", ""))
                if (!fsbFile.isFile) throw IllegalStateException("自定义 BGM 缓存已丢失，请重新选歌替换")
                val fsb5 = fsbFile.readBytes()
                val ch = p.optInt("channels", 2)
                val sr = p.optInt("sampleRate", 48000)
                val dur = p.optDouble("duration", 10.0).toFloat()
                val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
                val (b, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, bn, log)
                val unpacked = UnityFsBundle.unpack(pristine)
                val sf = UnityFsBundle.parseSerializedFile(unpacked.mainSerializedNode().data)
                val types = UnityTypeTree.parseTypesFromSerializedFile(unpacked.mainSerializedNode().data)
                val clipName = sf.objects.firstOrNull { it.classId == 83 }?.let { o ->
                    types.getOrNull(o.typeId)?.rootNode?.let { rn ->
                        runCatching { UnityTypeTree.readObject(rn, sf.objectBytes(o))["m_Name"] as? String }.getOrNull()
                    }
                } ?: throw IllegalStateException("BGM 包 $bn 中未找到 AudioClip")
                val patched = UnityFsBundle.patchAudioClipsInBundle(pristine, mapOf(clipName to (fsb5 to Triple(ch, sr, dur))))
                val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
                skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(bn to Triple(nh, nc, ns)))
                val refreshed = loadActiveModes()
                val origMb = refreshed.firstOrNull { it.id == r.id }?.bundles?.firstOrNull { it.bundleName == bn }
                val mb = ModeBundleRecord(
                    ModesTables.DEFAULT_PKG, bn,
                    origMb?.origFhash ?: b.fhash, origMb?.origFcrc ?: b.fcrc, origMb?.origFsize ?: b.fsize,
                    nh, nc, ns,
                )
                saveActiveModes(refreshed.map { if (it.id == r.id) it.copy(bundles = listOf(mb)) else it })
            }
            "style_video" -> {
                val bn = p.optString("bundleName", r.targetKey)
                val title = p.optString("title", bn)
                val sp = p.optDouble("speedOnly", 0.0)
                val mp4Path = p.optString("mp4Path", "")
                val f = mp4Path.takeIf { it.isNotEmpty() }?.let { File(it) }
                applyGameVideoFromFile(bn, title, f, speedOnly = sp, log = log)
            }
            "style_battle_result" -> {
                val layObj = JSONObject(p.optString("layoutJson", "{}"))
                val lay = BattleResultPatcher.layoutFromJson(layObj)
                applyBattleResultLayout(lay, log = log)
            }
            "style_signboard_voice" -> {
                val pid = p.optInt("petId", 0)
                val petName = p.optString("petName", "#$pid")
                val bubble = p.optString("bubbleText", "")
                val audioPath = p.optString("audioPath", "")
                val audioFile = audioPath.takeIf { it.isNotEmpty() }?.let { File(it) }?.takeIf { it.isFile }
                applySignboardVoice(pid, petName, bubble, audioFile, existingRecId = p.optInt("recId", 0), log = log)
            }
            "style_pet_entrance_voice" -> {
                val pid = p.optInt("petId", 0)
                val petName = p.optString("petName", "#$pid")
                val audioFile = File(p.optString("audioPath", ""))
                if (!audioFile.isFile) throw IllegalStateException("出场语音缓存文件已丢失，请重新选音频注入")
                applyPetEntranceVoice(pid, petName, audioFile, p.optBoolean("battleOnlyGate", true), log)
            }
            "style_pet_skill_voice" -> {
                val pid = p.optInt("petId", 0)
                val petName = p.optString("petName", "#$pid")
                val sid = p.optInt("skillId", 0)
                val sname = p.optString("skillName", "#$sid")
                val audioFile = File(p.optString("audioPath", ""))
                if (!audioFile.isFile) throw IllegalStateException("技能语音缓存文件已丢失，请重新选音频注入")
                applyPetSkillVoice(pid, petName, sid, sname, audioFile, p.optDouble("speedGuard", 2.0).toFloat(), log)
            }
            else -> throw IllegalStateException("暂不支持重载类型：${r.kind}")
        }
        clearPreviewCache()
        log("[模式重施] 已重新生效：${r.label}")
        "已重施生效：${r.label}"
    }

    /**
     * Batch re-apply all inactive mode/style records after official weekly updates (coalesces shared reconciles).
     */
    fun reloadAllInactiveModes(log: (String) -> Unit = {}): Pair<Int, Int> = synchronized(lock) {
        val status = inspectLiveStatus()
        val list = loadActiveModes()
        val inactive = list.filter { status[it.id] == false }
        if (inactive.isEmpty()) return 0 to 0

        var okCount = 0
        var needConfig = false
        var needSumoMaster = false
        var needLhUi = false
        var needLobby = false
        val doneBundles = HashSet<String>()

        for (r in inactive) {
            try {
                when (r.kind) {
                    "style_mintmark_rarity", "style_dynamic_bind", "sumo_dialogues" -> {
                        needConfig = true
                        okCount++
                    }
                    "sumo_diy" -> {
                        needSumoMaster = true
                        okCount++
                    }
                    "ac_player", "lh_diy", "lh_ui" -> {
                        needLhUi = true
                        needConfig = true
                        okCount++
                    }
                    "style_lobby_bg" -> {
                        val p = try { JSONObject(r.paramsJson) } catch (_: Throwable) { JSONObject() }
                        if (p.optString("mode") == "swap" && p.optString("syncedBgmBundle").isNotEmpty()) {
                            reloadModeRecord(r.id, log)
                        } else {
                            needLobby = true
                        }
                        okCount++
                    }
                    "style_atlas_img" -> {
                        val bn = try { JSONObject(r.paramsJson).optString("bundleName", "") } catch (_: Throwable) { "" }
                        if (bn.isNotEmpty() && doneBundles.add("atlas:$bn")) {
                            reconcileStyleAtlasBundle(bn, log)
                        }
                        okCount++
                    }
                    else -> {
                        reloadModeRecord(r.id, log)
                        okCount++
                    }
                }
            } catch (e: Throwable) {
                log("[模式重施失败] ${r.label}: ${e.message}")
            }
        }
        if (needSumoMaster) {
            try {
                reconcileSumoMasterAndConfig(log)
                cachedMasterFhash = ""; cachedMasterBundle = null; cachedMasterMeta = null
            } catch (e: Throwable) {
                log("[苏摩DIY重施失败] ${e.message}")
            }
        }
        if (needLhUi) {
            try {
                reconcileLittleHeroAndUiBundles(log)
            } catch (e: Throwable) {
                log("[小小精灵DIY重施失败] ${e.message}")
            }
        }
        if (needLobby) {
            try {
                reconcileLobbyBgBundle(log)
            } catch (e: Throwable) {
                log("[主页背景重施失败] ${e.message}")
            }
        }
        if (needConfig) {
            try {
                reconcileConfigPackage(log)
            } catch (e: Throwable) {
                log("[配置表重施失败] ${e.message}")
            }
        }
        clearPreviewCache()
        // Re-check exact live count after coalesced reconciles
        val after = inspectLiveStatus()
        val nowLive = inactive.count { after[it.id] == true }
        nowLive to inactive.size
    }

    fun restoreAllModes(log: (String) -> Unit = {}): String = synchronized(lock) {
        val list = loadActiveModes()
        if (list.isEmpty()) return "当前没有已生效的苏摩/群星牌修改"
        val byPkg = LinkedHashMap<String, LinkedHashMap<String, Triple<String, String, Long>>>()
        val rmBundles = HashSet<String>()
        val rmAssets = HashSet<String>()

        for (r in list) {
            for (b in r.bundles) {
                if (b.isVirtual) {
                    rmBundles.add(b.bundleName)
                    rmAssets.addAll(b.addedAssets.map { it.lowercase() })
                } else if (b.origFhash.isNotEmpty()) {
                    byPkg.getOrPut(b.pkg) { LinkedHashMap() }
                        .putIfAbsent(b.bundleName, Triple(b.origFhash, b.origFcrc, b.origFsize))
                }
            }
        }

        for ((pkg, upds) in byPkg) {
            val lm = skinEngine.loadManifest(pkg)
            skinEngine.commitManifestRebuilt(
                lm,
                bundleUpdates = upds,
                removeAssetPathsLower = if (pkg == ModesTables.DEFAULT_PKG) rmAssets else emptySet(),
                removeBundleNames = if (pkg == ModesTables.DEFAULT_PKG) rmBundles else emptySet(),
            )
        }
        saveActiveModes(emptyList())
        cachedMasterFhash = ""; cachedMasterBundle = null; cachedMasterMeta = null
        clearPreviewCache()
        log("[全部还原] 已恢复全部 ${list.size} 项苏摩/群星牌修改至官方状态")
        "已还原全部 ${list.size} 项苏摩 / 群星牌修改"
    }

    // =========================================================================
    // 10. Android v1.8.0: Battle Result Presets/ZIP, Pet Art (Half/Body),
    //     Exclusive Battle HeadFrames & SignBuffs, 5-Slot Voice & Signboard Studio
    // =========================================================================

    private fun loadOverlayRgbaFromPath(rawPath: String): StyleBundlePatcher.RgbaImage? {
        val p = rawPath.trim()
        if (p.isEmpty()) return null
        val bmp = if (p.startsWith(BattleResultPatcher.BUILTIN_PREFIX)) {
            val fn = p.removePrefix(BattleResultPatcher.BUILTIN_PREFIX).substringAfterLast('/')
            context.assets.open("battle_result_presets/$fn").use { BitmapFactory.decodeStream(it) }
        } else {
            val f = File(p)
            if (!f.isFile) null else BitmapFactory.decodeFile(f.absolutePath)
        } ?: return null
        return try {
            bitmapToRgbaImage(bmp)
        } finally {
            if (!bmp.isRecycled) bmp.recycle()
        }
    }

    fun applyBattleResultLayout(
        layout: BattleResultPatcher.LayoutCfg,
        overrideOverlayPngBytes: ByteArray? = null,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val finalLayout = if (overrideOverlayPngBytes != null) {
            val outF = File(customAssetsDir, "bresult_ov_${System.currentTimeMillis()}.png").apply {
                writeBytes(overrideOverlayPngBytes)
            }
            layout.copy(overlayPath = outF.absolutePath)
        } else {
            layout
        }
        val ovRgba = loadOverlayRgbaFromPath(finalLayout.overlayPath)
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val (b, pristine) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, BattleResultPatcher.RESULT_BUNDLE, log)
        val patched = BattleResultPatcher.patchBattleResultBundle(pristine, finalLayout, ovRgba)
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, patched)
        skinEngine.commitManifestRebuilt(lm, bundleUpdates = mapOf(b.name to Triple(nh, nc, ns)))

        val existing = loadActiveModes().firstOrNull { it.id == "style_bresult::pve" }
        val origMb = existing?.bundles?.firstOrNull { it.bundleName == b.name }
        val mb = ModeBundleRecord(
            ModesTables.DEFAULT_PKG, b.name,
            origMb?.origFhash ?: b.fhash, origMb?.origFcrc ?: b.fcrc, origMb?.origFsize ?: b.fsize,
            nh, nc, ns,
        )
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_bresult::pve",
                domain = "style",
                kind = "style_battle_result",
                targetKey = "pve",
                label = "战斗结算排版：${finalLayout.name}",
                detail = if (ovRgba != null) "含 1080p 真透明前景框 · 6 槽自定义" else "6 槽无框自定义版式",
                paramsJson = JSONObject().apply {
                    put("presetId", finalLayout.id)
                    put("layoutJson", finalLayout.toJson().toString())
                }.toString(),
                bundles = listOf(mb),
                timestamp = nowStr(),
            )
        )
        log("[战斗结算] 已写入结算版式「${finalLayout.name}」")
        "已生效战斗结算版式「${finalLayout.name}」（重启游戏生效）"
    }

    fun applyBattleResultPreset(presetId: String, log: (String) -> Unit = {}): String {
        val preset = BattleResultPatcher.builtinPresets().firstOrNull { it.id == presetId }
            ?: throw IllegalArgumentException("未找到内置结算预设：$presetId")
        return applyBattleResultLayout(preset, log = log)
    }

    fun importAndApplyBattleResultZip(zipUri: Uri, log: (String) -> Unit = {}): String {
        val zipBytes = context.contentResolver.openInputStream(zipUri)?.use { it.readBytes() }
            ?: throw IllegalStateException("无法读取所选模板压缩包")
        val imported = BattleResultPatcher.parseTemplateZip(zipBytes)
        return applyBattleResultLayout(imported.layout, overrideOverlayPngBytes = imported.overlayPngBytes, log = log)
    }

    // ---- Pet Half & Body Art Catalog & Patcher ----
    data class PetArtItem(
        val pid: String,
        val name: String,
        val hasHalf: Boolean,
        val hasBody: Boolean,
        val halfBundle: String,
        val bodyBundle: String,
        val modifiedHalf: Boolean,
        val modifiedBody: Boolean,
    )

    fun listPetArtItems(query: String = "", limit: Int = 80): List<PetArtItem> {
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val halfBundles = HashMap<Int, String>()
        val bodyBundles = HashMap<Int, String>()
        for (b in lm.parsed.bundles) {
            val low = b.name.lowercase()
            if (low.contains(StyleTables.PET_HALF_BUNDLE_PREFIX)) {
                halfBundles[b.index] = b.name
            } else if (low.contains(StyleTables.PET_BODY_BUNDLE_PREFIX)) {
                bodyBundles[b.index] = b.name
            }
        }
        val halfMap = HashMap<String, String>()
        val bodyMap = HashMap<String, String>()
        for ((ap, bid) in lm.parsed.assets) {
            val hb = halfBundles[bid]
            val bb = bodyBundles[bid]
            if (hb == null && bb == null) continue
            val low = ap.lowercase()
            val stem = low.substringAfterLast('/').substringBeforeLast('.')
            if (stem.isEmpty() || !stem.all { it.isDigit() }) continue
            if (hb != null && low.contains("/pet/half/")) halfMap[stem] = hb
            else if (bb != null && low.contains("/pet/body/")) bodyMap[stem] = bb
        }
        val active = loadActiveModes()
        val modHalf = active.filter { it.id.startsWith("style_img::pet_half::") }.map { it.targetKey }.toSet()
        val modBody = active.filter { it.id.startsWith("style_img::pet_body::") }.map { it.targetKey }.toSet()
        val q = query.trim().lowercase()
        val allPids = (halfMap.keys + bodyMap.keys).sortedByDescending { it.toLongOrNull() ?: 0L }
        val out = ArrayList<PetArtItem>(limit)
        for (pid in allPids) {
            val nm = skinEngine.getPetName(pid).takeIf { !it.startsWith("#") } ?: "精灵 #$pid"
            if (q.isNotEmpty() && !pid.contains(q) && !nm.lowercase().contains(q)) continue
            out.add(
                PetArtItem(
                    pid = pid,
                    name = nm,
                    hasHalf = halfMap.containsKey(pid),
                    hasBody = bodyMap.containsKey(pid),
                    halfBundle = halfMap[pid].orEmpty(),
                    bodyBundle = bodyMap[pid].orEmpty(),
                    modifiedHalf = pid in modHalf,
                    modifiedBody = pid in modBody,
                )
            )
            if (out.size >= limit) break
        }
        return out
    }

    fun loadPetArtPreview(artKind: String, pid: String, bundleName: String): Bitmap? {
        if (bundleName.isEmpty()) return null
        val cacheKey = "petart_${artKind}_$pid"
        previewCache.get(cacheKey)?.let { if (!it.isRecycled) return it }
        return try {
            val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
            val b = lm.parsed.bundleByName[bundleName] ?: return null
            loadDiskThumb(cacheKey, b.fhash)?.let { diskBmp ->
                previewCache.put(cacheKey, diskBmp)
                return diskBmp
            }
            val raw = readBundleBytesCached(ModesTables.DEFAULT_PKG, b, allowCdnPull = false) ?: return null
            val rgba = StyleBundlePatcher.extractSpriteOrTextureRgba(raw, pid)
            val bmp = rgbaImageToBitmap(rgba)
            previewCache.put(cacheKey, bmp)
            saveDiskThumb(cacheKey, b.fhash, bmp)
            bmp
        } catch (_: Throwable) {
            null
        }
    }

    fun replacePetArt(
        artKind: String, // "pet_half" | "pet_body"
        pid: String,
        petName: String,
        bundleName: String,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val kindCn = if (artKind == "pet_half") "半身像" else "全身立绘"
        val f = saveCustomPngFile("style_${artKind}_$pid", bitmap)
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_img::${artKind}::$pid",
                domain = "style",
                kind = "style_atlas_img",
                targetKey = pid,
                label = "精灵$kindCn：$petName (#$pid)",
                detail = "自定义$kindCn（结算优先展示）",
                paramsJson = JSONObject().apply {
                    put("category", artKind)
                    put("bundleName", bundleName)
                    put("itemName", pid)
                    put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileStyleAtlasBundle(bundleName, log)
        clearPreviewCache()
        log("[精灵立绘] 已替换 #$pid $petName $kindCn")
        "已替换「$petName」$kindCn！"
    }

    fun swapPetArtOfficial(
        artKind: String,
        targetPid: String,
        targetName: String,
        targetBundle: String,
        sourcePid: String,
        sourceName: String,
        sourceBundle: String,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val (_, srcRaw) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lm, sourceBundle, log)
        val srcRgba = StyleBundlePatcher.extractSpriteOrTextureRgba(srcRaw, sourcePid)
        val bmp = rgbaImageToBitmap(srcRgba)
        try {
            val msg = replacePetArt(artKind, targetPid, targetName, targetBundle, bmp, log)
            val id = "style_img::${artKind}::$targetPid"
            saveActiveModes(
                loadActiveModes().map { r ->
                    if (r.id == id) r.copy(detail = "🔄 官方立绘互换 ← $sourceName (#$sourcePid)") else r
                }
            )
            msg + " ← $sourceName"
        } finally {
            if (!bmp.isRecycled) bmp.recycle()
        }
    }

    // ---- Battle Exclusive HeadFrames, SignBuffs & 142 Pet/Skill Element Icons Catalog & Patcher ----
    data class BattleFxItem(
        val kind: String, // "headframe" | "signbuff" | "pettype"
        val bundleName: String,
        val spriteName: String,
        val title: String,
        val petNames: String,
        val desc: String,
        val modified: Boolean,
    )

    fun listBattleFxItems(kind: String, query: String = "", limit: Int = 160): List<BattleFxItem> {
        val bundleName = when (kind) {
            "headframe" -> StyleTables.BATTLE_HEADFRAME_BUNDLE
            "pettype" -> StyleTables.PET_TYPE_BUNDLE
            else -> StyleTables.BATTLE_SIGNBUFF_BUNDLE
        }
        val lmDef = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val b = lmDef.parsed.bundleByName[bundleName] ?: return emptyList()
        val raw = skinEngine.readBundleBytesOrApk(ModesTables.DEFAULT_PKG, b.fhash) ?: return emptyList()
        val sprites = StyleBundlePatcher.listSpritesInBundle(raw)
        val activeIds = loadActiveModes().filter { it.id.startsWith("style_img::bfx_${kind}::") }.map { it.targetKey }.toSet()
        val q = query.trim().lowercase()

        if (kind == "pettype") {
            val typeMap = HashMap<String, StyleTables.SkillTypeInfo>()
            try {
                val lmCfg = skinEngine.loadManifest(ModesTables.CONFIG_PKG)
                val cb = lmCfg.parsed.bundles.firstOrNull()
                val cRaw = cb?.let { skinEngine.readBundleBytesOrApk(ModesTables.CONFIG_PKG, it.fhash) }
                if (cRaw != null) {
                    val tbls = UnityFsBundle.readAllTextAssets(UnityFsBundle.unpack(cRaw), setOf("skilltypes"))
                    tbls.entries.firstOrNull { it.key.equals("skillTypes", ignoreCase = true) }?.value?.let {
                        typeMap.putAll(StyleTables.parseSkillTypesBytes(it))
                    }
                }
            } catch (_: Throwable) {}

            val sorted = sprites.sortedWith(compareBy(
                { it.name.toIntOrNull() ?: Int.MAX_VALUE },
                { it.name },
            ))
            val out = ArrayList<BattleFxItem>(limit)
            for (sp in sorted) {
                val info = typeMap[sp.name]
                val cn = info?.cnName ?: sp.name
                val tag = if (info?.isDouble == true) "双属性 · 对战顶栏/技能/背包全局生效" else "单属性 · 对战顶栏/技能/背包全局生效"
                val title = "「$cn」属性图标 (${sp.name})"
                if (q.isNotEmpty()) {
                    val hay = "${sp.name} $cn $title $tag".lowercase()
                    if (!hay.contains(q)) continue
                }
                out.add(
                    BattleFxItem(
                        kind = kind,
                        bundleName = bundleName,
                        spriteName = sp.name,
                        title = title,
                        petNames = "",
                        desc = tag,
                        modified = sp.name in activeIds,
                    )
                )
                if (out.size >= limit) break
            }
            return out
        }

        // Enrich from ConfigPackage signIcon_fight + effectIcon
        val signById = HashMap<Int, StyleTables.SignIconRecord>()
        val petNamesBySignId = HashMap<Int, LinkedHashSet<String>>()
        try {
            val lmCfg = skinEngine.loadManifest(ModesTables.CONFIG_PKG)
            val cb = lmCfg.parsed.bundles.firstOrNull()
            val cRaw = cb?.let { skinEngine.readBundleBytesOrApk(ModesTables.CONFIG_PKG, it.fhash) }
            if (cRaw != null) {
                val tbls = UnityFsBundle.readAllTextAssets(UnityFsBundle.unpack(cRaw), setOf("signicon_fight", "effecticon"))
                tbls.entries.firstOrNull { it.key.equals("signIcon_fight", ignoreCase = true) }?.value?.let {
                    signById.putAll(StyleTables.parseSignIconFightBytes(it))
                }
                val eiList = tbls.entries.firstOrNull { it.key.equals("effectIcon", ignoreCase = true) }?.value?.let {
                    StyleTables.parseEffectIconBytes(it)
                } ?: emptyList()
                for ((rid, rec) in signById) {
                    val set = petNamesBySignId.getOrPut(rid) { LinkedHashSet() }
                    for (pid in rec.directPids) set.add(skinEngine.getPetName(pid.toString()))
                    if (set.isEmpty() && rec.name.length >= 2) {
                        for (ei in eiList) {
                            if (ei.tags.any { it == rec.name } || ei.title == rec.name) {
                                ei.petIds.take(4).forEach { pid -> set.add(skinEngine.getPetName(pid.toString())) }
                            }
                        }
                    }
                }
            }
        } catch (_: Throwable) {}

        val out = ArrayList<BattleFxItem>(limit)
        for (sp in sprites) {
            val numMatch = Regex("(\\d+)").find(sp.name)?.groupValues?.getOrNull(1)?.toIntOrNull()
            val rec = numMatch?.let { signById[it] }
            val pNames = numMatch?.let { petNamesBySignId[it]?.take(4)?.joinToString(" / ") }.orEmpty()
            val title = rec?.name?.let { "$it (${sp.name})" } ?: sp.name
            val desc = rec?.des.orEmpty()
            if (q.isNotEmpty()) {
                val hay = "${sp.name} $title $pNames $desc".lowercase()
                if (!hay.contains(q)) continue
            }
            out.add(
                BattleFxItem(
                    kind = kind,
                    bundleName = bundleName,
                    spriteName = sp.name,
                    title = title,
                    petNames = pNames,
                    desc = desc,
                    modified = sp.name in activeIds,
                )
            )
            if (out.size >= limit) break
        }
        return out
    }

    fun loadBattleFxPreview(bundleName: String, spriteName: String): Bitmap? {
        val key = "bfx_${bundleName}_$spriteName"
        previewCache.get(key)?.takeIf { !it.isRecycled }?.let { return it }
        return try {
            val lm = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
            val b = lm.parsed.bundleByName[bundleName] ?: return null
            loadDiskThumb(key, b.fhash)?.let { diskBmp ->
                previewCache.put(key, diskBmp)
                return diskBmp
            }
            val raw = readBundleBytesCached(ModesTables.DEFAULT_PKG, b, allowCdnPull = false) ?: return null
            val rgba = StyleBundlePatcher.extractSpriteOrTextureRgba(raw, spriteName)
            val bmp = rgbaImageToBitmap(rgba)
            previewCache.put(key, bmp)
            saveDiskThumb(key, b.fhash, bmp)
            bmp
        } catch (_: Throwable) {
            null
        }
    }

    fun replaceBattleFxSprite(
        kind: String,
        bundleName: String,
        spriteName: String,
        title: String,
        bitmap: Bitmap,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val f = saveCustomPngFile("style_bfx_${kind}_$spriteName", bitmap)
        val kindCn = when (kind) {
            "headframe" -> "专属战斗头像框"
            "pettype" -> "属性图标"
            else -> "专属印记图标"
        }
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_img::bfx_${kind}::$spriteName",
                domain = "style",
                kind = "style_atlas_img",
                targetKey = spriteName,
                label = "$kindCn：$title",
                detail = "自定义替换 ($spriteName)",
                paramsJson = JSONObject().apply {
                    put("category", "bfx_$kind")
                    put("bundleName", bundleName)
                    put("itemName", spriteName)
                    put("pngPath", f.absolutePath)
                }.toString(),
                bundles = emptyList(),
                timestamp = nowStr(),
            )
        )
        reconcileStyleAtlasBundle(bundleName, log)
        clearPreviewCache()
        log("[战斗图标] 已替换 $kindCn $title")
        "已替换「$title」！"
    }

    // ---- Signboard (Main-Screen Lobby Voice & Bubble Text) & 5-Slot Pet Voice Studio ----
    data class SignboardItemView(
        val id: Int,
        val petId: Int,
        val petName: String,
        val content: String,
        val voice: String,
        val isCustom: Boolean,
    )

    fun listSignboardEntries(query: String = ""): List<SignboardItemView> {
        val lm = skinEngine.loadManifest(ModesTables.CONFIG_PKG)
        val b = lm.parsed.bundles.firstOrNull() ?: return emptyList()
        val raw = skinEngine.readBundleBytesOrApk(ModesTables.CONFIG_PKG, b.fhash) ?: return emptyList()
        val sbRaw = UnityFsBundle.readAllTextAssets(UnityFsBundle.unpack(raw), setOf("signboard"))
            .entries.firstOrNull { it.key.equals("Signboard", ignoreCase = true) }?.value ?: return emptyList()
        val rows = StyleTables.parseSignboardBytes(sbRaw)
        val customIds = loadActiveModes().filter { it.kind == "style_signboard_voice" }
            .mapNotNull { runCatching { JSONObject(it.paramsJson).optInt("recId", 0) }.getOrNull() }.toSet()
        val q = query.trim().lowercase()
        return rows.map { r ->
            val nm = skinEngine.getPetName(r.monId.toString()).takeIf { !it.startsWith("#") } ?: "精灵 #${r.monId}"
            SignboardItemView(r.id, r.monId, nm, r.content, r.voice, r.id in customIds)
        }.filter {
            q.isEmpty() || it.petName.lowercase().contains(q) || it.petId.toString().contains(q) || it.content.lowercase().contains(q)
        }.reversed()
    }

    private fun copyUriToCustomAudio(uri: Uri, prefix: String): File {
        val out = File(customAssetsDir, "${prefix}_${System.currentTimeMillis()}.aud")
        context.contentResolver.openInputStream(uri)?.use { inp ->
            out.outputStream().use { inp.copyTo(it) }
        } ?: throw IllegalStateException("无法读取所选音频文件")
        return out
    }

    fun applySignboardVoiceFromUri(
        petId: Int,
        petName: String,
        bubbleText: String,
        audioUri: Uri?,
        log: (String) -> Unit = {},
    ): String {
        val audioFile = audioUri?.let { copyUriToCustomAudio(it, "signboard_$petId") }
        return applySignboardVoice(petId, petName, bubbleText, audioFile, existingRecId = 0, log = log)
    }

    fun applySignboardVoice(
        petId: Int,
        petName: String,
        bubbleText: String,
        audioFile: File?,
        existingRecId: Int = 0,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        require(petId > 0) { "请选择有效的精灵" }
        val recId = if (existingRecId > 0) existingRecId else (800000 + (petId % 90000))
        val voiceId = if (audioFile != null && audioFile.isFile) "seerskin_sb_${petId}_$recId" else ""
        val extraBundles = ArrayList<ModeBundleRecord>()

        if (audioFile != null && audioFile.isFile) {
            val (pcm, sr, ch) = decodeAudioFileToPcm16(audioFile)
            val lmDef = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
            val tplName = if (lmDef.parsed.bundleByName.containsKey(StyleTables.PETSPEAKER_TEMPLATE_BUNDLE)) {
                StyleTables.PETSPEAKER_TEMPLATE_BUNDLE
            } else {
                lmDef.parsed.bundles.firstOrNull { it.name.startsWith("game_audios_bgm_") }?.name
                    ?: throw IllegalStateException("未找到可用的 AudioClip 模板包")
            }
            val (_, tplBytes) = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lmDef, tplName, log)
            val built = VoiceStudioPatcher.buildVirtualPetSpeakerBundle(tplBytes, voiceId, pcm, sr, ch)
            val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, built.bundleBytes)
            val existingB = lmDef.parsed.bundleByName[built.bundleName]
            val rmAssets = if (lmDef.parsed.assets.any { it.first.equals(built.assetPath, ignoreCase = true) }) {
                setOf(built.assetPath.lowercase())
            } else emptySet()
            if (existingB != null) {
                skinEngine.commitManifestRebuilt(
                    lmDef,
                    bundleUpdates = mapOf(built.bundleName to Triple(nh, nc, ns)),
                    removeAssetPathsLower = rmAssets,
                    extraAssets = listOf(YooManifest.AssetRecord("", built.assetPath, "", existingB.index, IntArray(0))),
                )
            } else {
                val bIdx = lmDef.parsed.bundles.size
                skinEngine.commitManifestRebuilt(
                    lmDef,
                    bundleUpdates = emptyMap(),
                    removeAssetPathsLower = rmAssets,
                    extraBundles = listOf(
                        YooManifest.BundleRecord(
                            index = bIdx, name = built.bundleName, unityCrc = 0,
                            fhash = nh, fcrc = nc, fsize = ns, isRaw = false, loadMethod = 0,
                            tags = emptyList(), refIds = IntArray(0),
                            off = 0, fhashOff = 0, fcrcOff = 0, fsizeOff = 0,
                        )
                    ),
                    extraAssets = listOf(YooManifest.AssetRecord("", built.assetPath, "", bIdx, IntArray(0))),
                )
            }
            extraBundles.add(
                ModeBundleRecord(
                    pkg = ModesTables.DEFAULT_PKG,
                    bundleName = built.bundleName,
                    origFhash = "", origFcrc = "", origFsize = 0L,
                    newFhash = nh, newFcrc = nc, newFsize = ns,
                    isVirtual = true,
                    addedAssets = listOf(built.assetPath),
                )
            )
        }

        upsertModeRecord(
            ActiveModeRecord(
                id = "style_signboard::$petId",
                domain = "style",
                kind = "style_signboard_voice",
                targetKey = petId.toString(),
                label = "看板语音：$petName (#$petId)",
                detail = (if (voiceId.isNotEmpty()) "🗣️ 自定义语音 · " else "💬 气泡台词 · ") + bubbleText.take(26),
                paramsJson = JSONObject().apply {
                    put("petId", petId)
                    put("petName", petName)
                    put("recId", recId)
                    put("bubbleText", bubbleText)
                    put("voiceId", voiceId)
                    put("audioPath", audioFile?.absolutePath ?: "")
                }.toString(),
                bundles = extraBundles,
                timestamp = nowStr(),
            )
        )
        reconcileConfigPackage(log)
        log("[看板语音] 已为 #$petId $petName 写入看板台词" + if (voiceId.isNotEmpty()) "与语音" else "")
        "已写入「$petName」主界面看板" + if (voiceId.isNotEmpty()) "台词与语音！" else "台词！"
    }

    private fun loadAudioSourceAndClipTemplates(log: (String) -> Unit): Pair<
        Pair<VoiceStudioPatcher.RawSerializedTypeBlob, MutableMap<String, Any?>>,
        Pair<VoiceStudioPatcher.RawSerializedTypeBlob, MutableMap<String, Any?>>,
    > {
        val lmDef = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        // Official AudioSource (82) lives in `game_scenes_map_2168` and AudioClip (83) in `game_audios_cv_petspeaker`
        // (auto-fetches from official Android CDN if not yet cached locally!)
        val asRaw = readPristineBundleBytes(ModesTables.DEFAULT_PKG, lmDef, "game_scenes_map_2168", log).second
        val acRaw = readPristineBundleBytes(
            ModesTables.DEFAULT_PKG,
            lmDef,
            if (lmDef.parsed.bundleByName.containsKey(StyleTables.PETSPEAKER_TEMPLATE_BUNDLE)) {
                StyleTables.PETSPEAKER_TEMPLATE_BUNDLE
            } else {
                lmDef.parsed.bundles.firstOrNull { it.name.startsWith("game_audios_bgm_") }?.name
                    ?: throw IllegalStateException("未找到可用的 AudioClip 模板包")
            },
            log,
        ).second
        val asTpl = VoiceStudioPatcher.extractTemplateFromBundle(asRaw, 82)
        val acTpl = VoiceStudioPatcher.extractTemplateFromBundle(acRaw, 83)
        return asTpl to acTpl
    }

    fun applyPetEntranceVoiceFromUri(
        petId: Int,
        petName: String,
        audioUri: Uri,
        battleOnlyGate: Boolean = true,
        log: (String) -> Unit = {},
    ): String {
        val f = copyUriToCustomAudio(audioUri, "entrance_$petId")
        return applyPetEntranceVoice(petId, petName, f, battleOnlyGate, log)
    }

    fun applyPetEntranceVoice(
        petId: Int,
        petName: String,
        audioFile: File,
        battleOnlyGate: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val (pcm, sr, ch) = decodeAudioFileToPcm16(audioFile)
        val (asTpl, acTpl) = loadAudioSourceAndClipTemplates(log)
        val lmPet = skinEngine.loadManifest(AndroidSkinEngine.PET_PKG)
        val bn = "ppets_$petId"
        val (b, pristine) = readPristineBundleBytes(AndroidSkinEngine.PET_PKG, lmPet, bn, log)
        val patched = VoiceStudioPatcher.injectAudioSourceIntoBundle(
            targetBundleBytes = pristine,
            asTemplate = asTpl,
            acTemplate = acTpl,
            pcmBytes = pcm,
            sampleRate = sr,
            channels = ch,
            clipName = "seerskin_appear_voice",
            volume = 1.0f,
            battleOnlyGate = battleOnlyGate,
        )
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(AndroidSkinEngine.PET_PKG, patched)
        skinEngine.commitManifestRebuilt(lmPet, bundleUpdates = mapOf(bn to Triple(nh, nc, ns)))

        val existing = loadActiveModes().firstOrNull { it.id == "style_voice_appear::$petId" }
        val origMb = existing?.bundles?.firstOrNull { it.bundleName == bn }
        val mb = ModeBundleRecord(
            AndroidSkinEngine.PET_PKG, bn,
            origMb?.origFhash ?: b.fhash, origMb?.origFcrc ?: b.fcrc, origMb?.origFsize ?: b.fsize,
            nh, nc, ns,
        )
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_voice_appear::$petId",
                domain = "style",
                kind = "style_pet_entrance_voice",
                targetKey = petId.toString(),
                label = "登场语音：$petName (#$petId)",
                detail = if (battleOnlyGate) "🎙️ 3D 战斗门控（背包静音）" else "🎙️ 全场景登场触发",
                paramsJson = JSONObject().apply {
                    put("petId", petId)
                    put("petName", petName)
                    put("audioPath", audioFile.absolutePath)
                    put("battleOnlyGate", battleOnlyGate)
                }.toString(),
                bundles = listOf(mb),
                timestamp = nowStr(),
            )
        )
        log("[登场语音] 已注入 #$petId $petName 原生 AudioSource")
        "已为「$petName」注入登场语音！"
    }

    fun applyPetSkillVoiceFromUri(
        petId: Int,
        petName: String,
        skillId: Int,
        skillName: String,
        audioUri: Uri,
        speedGuard: Float = 2.0f,
        log: (String) -> Unit = {},
    ): String {
        val f = copyUriToCustomAudio(audioUri, "skill_${petId}_$skillId")
        return applyPetSkillVoice(petId, petName, skillId, skillName, f, speedGuard, log)
    }

    fun applyPetSkillVoice(
        petId: Int,
        petName: String,
        skillId: Int,
        skillName: String,
        audioFile: File,
        speedGuard: Float = 2.0f,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val (pcm, sr, ch) = decodeAudioFileToPcm16(audioFile)
        val (asTpl, acTpl) = loadAudioSourceAndClipTemplates(log)
        val lmPet = skinEngine.loadManifest(AndroidSkinEngine.PET_PKG)
        // Borrow any small cached ppets_* bundle as clean FTRuntime skeleton
        val skelBundle = lmPet.parsed.bundles
            .filter { it.name.startsWith("ppets_") && it.fsize in 20_000L..2_500_000L }
            .sortedBy { it.fsize }
            .firstNotNullOfOrNull { cand ->
                skinEngine.readBundleBytesOrApk(AndroidSkinEngine.PET_PKG, cand.fhash)
            } ?: throw IllegalStateException("未找到可用的 ppets 基础骨架包")

        val hashInt = ("${petId}_$skillId".hashCode() and 0x7FFFFFFF) % 900000
        val vsid = 88000000 + hashInt
        val built = VoiceStudioPatcher.buildVirtualSkillVoiceBundle(
            ppetsSkeletonBundleBytes = skelBundle,
            asTemplate = asTpl,
            acTemplate = acTpl,
            virtualSkillId = vsid,
            pcmBytes = pcm,
            sampleRate = sr,
            channels = ch,
            speedGuard = speedGuard,
        )

        val lmDef = skinEngine.loadManifest(ModesTables.DEFAULT_PKG)
        val (nh, nc, ns) = skinEngine.writePatchedCacheBundle(ModesTables.DEFAULT_PKG, built.bundleBytes)
        val existingB = lmDef.parsed.bundleByName[built.bundleName]
        val rmAssets = if (lmDef.parsed.assets.any { it.first.equals(built.assetPath, ignoreCase = true) }) {
            setOf(built.assetPath.lowercase())
        } else emptySet()
        if (existingB != null) {
            skinEngine.commitManifestRebuilt(
                lmDef,
                bundleUpdates = mapOf(built.bundleName to Triple(nh, nc, ns)),
                removeAssetPathsLower = rmAssets,
                extraAssets = listOf(YooManifest.AssetRecord("", built.assetPath, "", existingB.index, IntArray(0))),
            )
        } else {
            val bIdx = lmDef.parsed.bundles.size
            skinEngine.commitManifestRebuilt(
                lmDef,
                bundleUpdates = emptyMap(),
                removeAssetPathsLower = rmAssets,
                extraBundles = listOf(
                    YooManifest.BundleRecord(
                        index = bIdx, name = built.bundleName, unityCrc = 0,
                        fhash = nh, fcrc = nc, fsize = ns, isRaw = false, loadMethod = 0,
                        tags = emptyList(), refIds = IntArray(0),
                        off = 0, fhashOff = 0, fcrcOff = 0, fsizeOff = 0,
                    )
                ),
                extraAssets = listOf(YooManifest.AssetRecord("", built.assetPath, "", bIdx, IntArray(0))),
            )
        }

        val vmb = ModeBundleRecord(
            pkg = ModesTables.DEFAULT_PKG,
            bundleName = built.bundleName,
            origFhash = "", origFcrc = "", origFsize = 0L,
            newFhash = nh, newFcrc = nc, newFsize = ns,
            isVirtual = true,
            addedAssets = listOf(built.assetPath),
        )
        upsertModeRecord(
            ActiveModeRecord(
                id = "style_voice_skill::${petId}::$skillId",
                domain = "style",
                kind = "style_pet_skill_voice",
                targetKey = "${petId}_$skillId",
                label = "技能配音：$petName · $skillName",
                detail = "🎙️ 技能 #$skillId · ${speedGuard}x 倍速保护",
                paramsJson = JSONObject().apply {
                    put("petId", petId)
                    put("petName", petName)
                    put("skillId", skillId)
                    put("skillName", skillName)
                    put("virtualSkillId", vsid)
                    put("actionName", "")
                    put("audioPath", audioFile.absolutePath)
                    put("speedGuard", speedGuard.toDouble())
                }.toString(),
                bundles = listOf(vmb),
                timestamp = nowStr(),
            )
        )
        reconcileConfigPackage(log)
        log("[技能配音] 已为 #$petId $petName 技能「$skillName (#$skillId)」绑定语音")
        "已为「$petName · $skillName」绑定技能语音！"
    }
}
