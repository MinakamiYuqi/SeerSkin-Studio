package com.minakami.seerskin.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import com.minakami.seerskin.storage.StorageBridge
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.zip.ZipFile

/**
 * Full-featured Android skin engine v1.1.0:
 *  - Local live catalog from ConfigPackage/monsters.bytes (6,500+ pets + Transform & modelKind auto-detection)
 *  - Free pet swap + dual-form linked swap + 200x200 ASTC_6x6 head sync
 *  - SkillTimeline Spine 4.0 detection, 10 pet videos lossless speed-up (0.25x-10x) & MP4 replace
 *  - Full SkillTimeline acceleration (m_InfiniteClip, m_StreamedClip, FixedLength) to eliminate post-video stall
 *  - Cross-arch multi-form special call (4950 -> 1400871) with atomic Effects routing alias injection
 *  - Built-in author-made Nailong delta-patch synthesis (4K/8K ASTC_5x5 + head)
 *  - Custom gallery PNG head injection & custom atlas PNG import/export
 *  - Live active-status inspection, one-tap reload & byte-exact restore
 */
class AndroidSkinEngine(
    private val context: Context,
    val bridge: StorageBridge,
) {
    companion object {
        const val PET_PKG = "PetAnimPackage"
        const val HEAD_PKG = "DefaultPackage"
        const val CONFIG_PKG = "ConfigPackage"
        const val ANDROID_CDN_ROOT = "https://newseer.61.com/Assets/Android"
        private const val PET_PREFAB_FMT = "assets/pets/%s.prefab"
        private const val HEAD_ASSET_FMT = "assets/art/ui/assets/pet/head/%s.png"
        private const val SKILLTIMELINE_SPINE_PREFIX = "pskilltimeline_spines_"
        private const val SKILLTIMELINE_VIDEO_PREFIX = "pskilltimeline_videos_"
        private const val GAME_VIDEO_PREFIX = "pgame_videos_"
        private const val SHARE_SKILLTIMELINE_VIDEO_FMT = "defaultpackage_share_assets_skilltimeline_videos_%s.bundle"
        private const val CONFIG_MONSTERS_PATH = "assets/game/configs/bytes/monsters.bytes"
        private const val CONFIG_POLY_PATH = "assets/game/configs/bytes/pet_skin_poly.bytes"

        fun statusKey(targetPid: String, isVideo: Boolean): String =
            if (isVideo) "$targetPid::video" else targetPid

        internal fun parsePetIdList(raw: String): List<String> {
            val out = ArrayList<String>()
            val tokens = raw.trim().split(Regex("[\\s,，;；/]+"))
            for (tok in tokens) {
                if (tok.isEmpty()) continue
                require(tok.all { it.isDigit() }) { "非法的精灵序号：$tok（请输入纯数字，多个序号用逗号或空格分隔）" }
                if (tok !in out) out.add(tok)
            }
            return out
        }
    }

    data class PetCatalogItem(
        val id: String,
        val name: String,
        val transform: Int,
        val isSkinRange: Boolean,
        val cached: Boolean,
        val modelKind: String = if (cached) "ppets" else "uncached", // ppets | skilltimeline | real_id | uncached
        val realId: Int = 0,
    )

    data class PetVideoItem(
        val pid: String,
        val name: String,
        val bundleName: String,
        val kind: String, // skilltimeline | game_video
        val cached: Boolean,
        val shareCached: Boolean = false,
        val hasTimeline: Boolean,
        val isModified: Boolean,
        val speed: Double,
        val width: Int,
        val height: Int,
        val fps: Double,
        val durationSec: Double,
        val sizeBytes: Long,
        val reencoded: Boolean = false,
    )

    data class BuiltinSkinItem(
        val id: String,
        val pid: String,
        val title: String,
        val petName: String,
        val author: String,
        val tags: List<String>,
        val desc: String,
        val texName: String,
        val patchCount: Int,
        val cached: Boolean,
    )

    data class ActiveSwapRecord(
        val pkg: String,
        val targetPid: String,
        val skinLabel: String,
        val kind: String,
        val bundleName: String,
        val origFhash: String,
        val origFcrc: String,
        val origFsize: Long,
        val newFhash: String,
        val backupPath: String,
        val time: String,
        val extraJson: String = "",
    )

    data class LiveStatus(
        val live: Boolean,
        val reason: String,
    )

    private val dataRoot: File by lazy { File(context.filesDir, "userdata").apply { mkdirs() } }
    private val backupDir: File by lazy { File(dataRoot, "backup/original_bundles").apply { mkdirs() } }
    private val headCacheDir: File by lazy { File(dataRoot, "head_cache").apply { mkdirs() } }
    private val activeSwapsFile: File by lazy { File(dataRoot, "active_swaps.json") }
    private val lock = Any()

    private var cachedCatalog: List<PetCatalogItem> = emptyList()
    private var cachedNameMap: Map<String, String> = emptyMap()
    private var cachedRealIdMap: Map<String, Int> = emptyMap()
    private val videoMetaCache = HashMap<String, SkillTimelinePatcher.VideoClipMeta>()

    private fun nowStr(): String =
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

    private fun cleanPid(pid: String): String {
        val s = pid.trim()
        require(s.isNotEmpty() && s.all { it.isDigit() }) { "无效的精灵序号：$pid" }
        return s
    }

    // ------------------------------------------------------------------
    // Manifest & Backup Helpers
    // ------------------------------------------------------------------
    data class LoadedManifest(
        val version: String,
        val bytesPath: String,
        val hashPath: String,
        val raw: ByteArray,
        val parsed: YooManifest.ParsedManifest,
    )

    fun loadManifest(pkg: String): LoadedManifest {
        val mdir = "${StorageBridge.YOO_ROOT}/$pkg/ManifestFiles"
        val verPath = "$mdir/PackageManifest_$pkg.version"
        val ver = String(bridge.readBytes(verPath), Charsets.UTF_8).trim()
        val bytesPath = "$mdir/PackageManifest_${pkg}_$ver.bytes"
        val hashPath = "$mdir/PackageManifest_${pkg}_$ver.hash"
        val raw = bridge.readBytes(bytesPath)
        val parsed = YooManifest.parse(raw)
        return LoadedManifest(ver, bytesPath, hashPath, raw, parsed)
    }

    private fun remoteBundleDataPath(pkg: String, fhash: String): String =
        "${StorageBridge.YOO_ROOT}/$pkg/CacheBundleFiles/${fhash.take(2)}/$fhash/__data"

    private fun remoteBundleInfoPath(pkg: String, fhash: String): String =
        "${StorageBridge.YOO_ROOT}/$pkg/CacheBundleFiles/${fhash.take(2)}/$fhash/__info"

    private fun findGameApkPath(): String? = try {
        context.packageManager.getApplicationInfo(StorageBridge.GAME_PKG, 0).sourceDir
    } catch (_: Throwable) {
        null
    }

    /**
     * Read official bundle bytes from sdcard YooAsset CacheBundleFiles first, falling back to
     * built-in `assets/yoo/<pkg>/<fhash>` inside the game's base.apk when not yet cached externally.
     */
    private fun readBundleBytesOrApk(pkg: String, fhash: String): ByteArray? {
        val remote = remoteBundleDataPath(pkg, fhash)
        if (bridge.exists(remote)) {
            return bridge.readBytes(remote)
        }
        val apkPath = findGameApkPath() ?: return null
        return try {
            ZipFile(apkPath).use { zf ->
                val entry = zf.getEntry("assets/yoo/$pkg/$fhash")
                    ?: zf.getEntry("assets/yoo/$pkg/$fhash.bundle")
                    ?: return@use null
                zf.getInputStream(entry).use { it.readBytes() }
            }
        } catch (_: Throwable) {
            null
        }
    }

    private fun preserveOriginalBundle(pkg: String, origFhash: String, remoteDataPath: String): File {
        val dst = File(backupDir, "$pkg/${origFhash.take(2)}/$origFhash/__data")
        if (!dst.isFile) {
            if (bridge.exists(remoteDataPath)) {
                bridge.copyToLocalFile(remoteDataPath, dst)
            } else {
                val apkBytes = readBundleBytesOrApk(pkg, origFhash)
                if (apkBytes != null) {
                    dst.parentFile?.mkdirs()
                    dst.writeBytes(apkBytes)
                }
            }
        }
        return dst
    }

    /**
     * Download an official uncached bundle from the NewSeer Android CDN, verify its MD5,
     * cache it into `<YOO_ROOT>/<pkg>/CacheBundleFiles`, and store a pristine backup copy.
     */
    private fun downloadOfficialBundleFromCdn(
        pkg: String,
        bundle: YooManifest.BundleRecord,
        log: (String) -> Unit = {},
    ): ByteArray {
        val url = "$ANDROID_CDN_ROOT/$pkg/${bundle.fhash}"
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15000
            readTimeout = 30000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "UnityPlayer/2022.3")
            setRequestProperty("Connection", "close")
        }
        val bytes = try {
            val code = conn.responseCode
            if (code != HttpURLConnection.HTTP_OK) {
                throw IllegalStateException("官服 CDN 返回 HTTP $code（${bundle.name}）")
            }
            val expectedLen = if (bundle.fsize > 0L && bundle.fsize < Int.MAX_VALUE) bundle.fsize.toInt() else 64 * 1024
            val baos = ByteArrayOutputStream(expectedLen)
            val buf = ByteArray(64 * 1024)
            val deadlineNs = System.nanoTime() + 60_000_000_000L
            conn.inputStream.use { ins ->
                while (true) {
                    if (System.nanoTime() > deadlineNs) {
                        throw IllegalStateException("官服 CDN 下载超时（${bundle.name}，已下载 ${baos.size() / 1024} KB）")
                    }
                    val n = ins.read(buf)
                    if (n <= 0) break
                    baos.write(buf, 0, n)
                }
            }
            baos.toByteArray()
        } finally {
            conn.disconnect()
        }
        val actualMd5 = YooManifest.computeMd5(bytes)
        if (!actualMd5.equals(bundle.fhash, ignoreCase = true)) {
            throw IllegalStateException("官服 CDN 下载校验失败：${bundle.name} 期望 MD5 ${bundle.fhash}，实际 $actualMd5")
        }
        bridge.writeBytes(remoteBundleDataPath(pkg, bundle.fhash), bytes)
        bridge.writeBytes(
            remoteBundleInfoPath(pkg, bundle.fhash),
            YooManifest.buildCacheInfoBytes(bundle.fcrc, bundle.fsize),
        )
        val bak = File(backupDir, "$pkg/${bundle.fhash.take(2)}/${bundle.fhash}/__data")
        if (!bak.isFile) {
            bak.parentFile?.mkdirs()
            bak.writeBytes(bytes)
        }
        log("[云端拉取] 已从官服 CDN 下载 $pkg/${bundle.name} (${bytes.size / 1024} KB，MD5 校验通过)")
        return bytes
    }

    private fun ensureBundleCached(
        pkg: String,
        bundle: YooManifest.BundleRecord,
        log: (String) -> Unit = {},
    ): ByteArray {
        readBundleBytesOrApk(pkg, bundle.fhash)?.let { return it }
        return downloadOfficialBundleFromCdn(pkg, bundle, log)
    }

    private fun writePatchedCacheBundle(pkg: String, dataBytes: ByteArray): Triple<String, String, Long> {
        val newHash = YooManifest.computeMd5(dataBytes)
        val newCrc = YooManifest.computeYooCrc(dataBytes)
        val newSize = dataBytes.size.toLong()
        val infoBytes = YooManifest.buildCacheInfoBytes(newCrc, newSize)
        bridge.writeBytes(remoteBundleDataPath(pkg, newHash), dataBytes)
        bridge.writeBytes(remoteBundleInfoPath(pkg, newHash), infoBytes)
        return Triple(newHash, newCrc, newSize)
    }

    private fun commitManifestUpdates(lm: LoadedManifest, updates: List<YooManifest.PatchUpdate>) {
        if (updates.isEmpty()) return
        val newRaw = YooManifest.patchManifestBytes(lm.raw, updates)
        val newMd5 = YooManifest.computeMd5(newRaw).toByteArray(Charsets.US_ASCII)
        bridge.writeBytes(lm.bytesPath, newRaw)
        bridge.writeBytes(lm.hashPath, newMd5)
    }

    private fun commitManifestRebuilt(
        lm: LoadedManifest,
        bundleUpdates: Map<String, Triple<String, String, Long>>,
        extraAssets: List<YooManifest.AssetRecord> = emptyList(),
        removeAssetPathsLower: Set<String> = emptySet(),
    ) {
        val newRaw = YooManifest.rebuildManifestBytes(
            manifest = lm.parsed,
            bundleUpdates = bundleUpdates,
            extraAssets = extraAssets,
            removeAssetPathsLower = removeAssetPathsLower,
        )
        val newMd5 = YooManifest.computeMd5(newRaw).toByteArray(Charsets.US_ASCII)
        bridge.writeBytes(lm.bytesPath, newRaw)
        bridge.writeBytes(lm.hashPath, newMd5)
    }

    private fun parseExtraJson(s: String): JSONObject =
        if (s.isBlank()) JSONObject() else try {
            JSONObject(s)
        } catch (_: Throwable) {
            JSONObject()
        }

    // ------------------------------------------------------------------
    // Active Swaps Persistence
    // ------------------------------------------------------------------
    fun loadActiveSwaps(): MutableList<ActiveSwapRecord> {
        if (!activeSwapsFile.isFile) return mutableListOf()
        return try {
            val arr = JSONArray(activeSwapsFile.readText(Charsets.UTF_8))
            val list = ArrayList<ActiveSwapRecord>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                list.add(
                    ActiveSwapRecord(
                        pkg = o.getString("pkg"),
                        targetPid = o.getString("targetPid"),
                        skinLabel = o.getString("skinLabel"),
                        kind = o.getString("kind"),
                        bundleName = o.getString("bundleName"),
                        origFhash = o.getString("origFhash"),
                        origFcrc = o.getString("origFcrc"),
                        origFsize = o.getLong("origFsize"),
                        newFhash = o.getString("newFhash"),
                        backupPath = o.getString("backupPath"),
                        time = o.optString("time", ""),
                        extraJson = o.optString("extraJson", ""),
                    )
                )
            }
            list
        } catch (_: Throwable) {
            mutableListOf()
        }
    }

    private fun saveActiveSwaps(list: List<ActiveSwapRecord>) {
        val arr = JSONArray()
        for (r in list) {
            arr.put(
                JSONObject().apply {
                    put("pkg", r.pkg)
                    put("targetPid", r.targetPid)
                    put("skinLabel", r.skinLabel)
                    put("kind", r.kind)
                    put("bundleName", r.bundleName)
                    put("origFhash", r.origFhash)
                    put("origFcrc", r.origFcrc)
                    put("origFsize", r.origFsize)
                    put("newFhash", r.newFhash)
                    put("backupPath", r.backupPath)
                    put("time", r.time)
                    if (r.extraJson.isNotEmpty()) put("extraJson", r.extraJson)
                }
            )
        }
        val tmp = File(activeSwapsFile.parentFile, ".tmp_swaps.json")
        tmp.writeText(arr.toString(2), Charsets.UTF_8)
        tmp.renameTo(activeSwapsFile)
    }

    private fun upsertRecord(
        records: MutableList<ActiveSwapRecord>,
        pkg: String,
        targetPid: String,
        skinLabel: String,
        kind: String,
        bundle: YooManifest.BundleRecord,
        newFhash: String,
        backupFile: File,
        extraJson: String = "",
    ) {
        // Preserve original official hash/crc/size if this bundle was already modded earlier
        val prevForBundle = records.firstOrNull { it.pkg == pkg && it.bundleName == bundle.name }
        val origFhash = prevForBundle?.origFhash ?: bundle.fhash
        val origFcrc = prevForBundle?.origFcrc ?: bundle.fcrc
        val origFsize = prevForBundle?.origFsize ?: bundle.fsize
        val origBak = prevForBundle?.backupPath ?: backupFile.absolutePath

        val isVid = kind == "pet_video"
        records.removeAll { it.pkg == pkg && it.targetPid == targetPid && it.bundleName == bundle.name && (it.kind == "pet_video") == isVid }
        records.add(
            ActiveSwapRecord(
                pkg = pkg,
                targetPid = targetPid,
                skinLabel = skinLabel,
                kind = kind,
                bundleName = bundle.name,
                origFhash = origFhash,
                origFcrc = origFcrc,
                origFsize = origFsize,
                newFhash = newFhash,
                backupPath = origBak,
                time = nowStr(),
                extraJson = extraJson,
            )
        )
    }

    // ------------------------------------------------------------------
    // 1. Live Local Catalog & Head Extraction
    // ------------------------------------------------------------------
    fun loadCatalog(forceRefresh: Boolean = false, log: (String) -> Unit = {}): List<PetCatalogItem> {
        if (!forceRefresh && cachedCatalog.isNotEmpty()) return cachedCatalog

        val petLm = loadManifest(PET_PKG)
        val cachedHashes = bridge.listCachedBundleHashes(PET_PKG)
        val cfgLm = loadManifest(CONFIG_PKG)

        val monHit = cfgLm.parsed.findAsset("assets/game/configs/bytes/monsters.bytes")
            ?: cfgLm.parsed.assets.firstOrNull { it.first.lowercase().endsWith("/monsters.bytes") }
                ?.let { it.first to cfgLm.parsed.bundles[it.second] }
            ?: throw IllegalStateException("未在 ConfigPackage 清单中找到 monsters.bytes")

        val cfgBytes = bridge.readBytes(remoteBundleDataPath(CONFIG_PKG, monHit.second.fhash))
        val cfgBundle = UnityFsBundle.unpack(cfgBytes)
        val cfgSf = UnityFsBundle.parseSerializedFile(cfgBundle.mainSerializedNode().data)
        val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")
            ?: throw IllegalStateException("ConfigPackage 中未找到 monsters TextAsset")
        val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)

        // Build maps of petId -> cached boolean (ppets + SkillTimeline Spine 4.0)
        val cachedPpetsPids = HashSet<String>()
        for ((apath, bid) in petLm.parsed.assets) {
            val b = petLm.parsed.bundles[bid]
            if (b.fhash in cachedHashes && apath.lowercase().startsWith("assets/pets/")) {
                val pid = apath.substringAfterLast('/').substringBefore('.')
                cachedPpetsPids.add(pid)
            }
        }
        val spinePids = HashSet<String>()
        val cachedSpinePids = HashSet<String>()
        for (b in petLm.parsed.bundles) {
            if (!b.name.startsWith(SKILLTIMELINE_SPINE_PREFIX)) continue
            val pid = b.name.removePrefix(SKILLTIMELINE_SPINE_PREFIX)
            if (pid.isNotEmpty() && pid.all { it.isDigit() } && (pid.toIntOrNull() ?: 0) > 0) {
                spinePids.add(pid)
                if (b.fhash in cachedHashes) cachedSpinePids.add(pid)
            }
        }

        val items = ArrayList<PetCatalogItem>(monsters.size)
        val names = HashMap<String, String>(monsters.size)
        val realIds = HashMap<String, Int>(monsters.size)
        for (m in monsters.values) {
            val pidStr = m.petId.toString()
            names[pidStr] = m.name
            if (m.realId > 0) realIds[pidStr] = m.realId
            if (m.transform > 0) {
                val tfStr = m.transform.toString()
                if (tfStr !in names) names[tfStr] = "${m.name}（变形后）"
            }
            val modelKind = when {
                pidStr in cachedPpetsPids -> "ppets"
                pidStr in cachedSpinePids -> "skilltimeline"
                m.realId > 0 -> "real_id"
                else -> "uncached"
            }
            items.add(
                PetCatalogItem(
                    id = pidStr,
                    name = m.name,
                    transform = m.transform,
                    isSkinRange = m.petId > 6000,
                    cached = modelKind == "ppets" || modelKind == "skilltimeline",
                    modelKind = modelKind,
                    realId = m.realId,
                )
            )
        }
        // Also include any skin/special assets present in PetAnimPackage manifest not in monsters.bytes
        for ((apath, bid) in petLm.parsed.assets) {
            if (!apath.lowercase().startsWith("assets/pets/")) continue
            val pid = apath.substringAfterLast('/').substringBefore('.')
            if (pid.all { it.isDigit() } && pid !in names) {
                val b = petLm.parsed.bundles[bid]
                val nm = "精灵 #$pid"
                names[pid] = nm
                val isCached = b.fhash in cachedHashes
                items.add(
                    PetCatalogItem(
                        id = pid,
                        name = nm,
                        transform = 0,
                        isSkinRange = (pid.toIntOrNull() ?: 0) > 6000,
                        cached = isCached,
                        modelKind = if (isCached) "ppets" else "uncached",
                    )
                )
            }
        }

        items.sortBy { it.id.toLongOrNull() ?: Long.MAX_VALUE }
        cachedCatalog = items
        cachedNameMap = names
        cachedRealIdMap = realIds
        log("[图鉴] 已解析本地安卓图鉴 ${items.size} 只精灵（传统缓存 ${cachedPpetsPids.size}，Spine演出 ${cachedSpinePids.size}/${spinePids.size}）")
        return items
    }

    private fun ensureRealIdMapLoaded(): Map<String, Int> {
        if (cachedRealIdMap.isNotEmpty()) return cachedRealIdMap
        try {
            val cfgLm = loadManifest(CONFIG_PKG)
            val monHit = cfgLm.parsed.findAsset("assets/game/configs/bytes/monsters.bytes")
                ?: cfgLm.parsed.assets.firstOrNull { it.first.lowercase().endsWith("/monsters.bytes") }
                    ?.let { it.first to cfgLm.parsed.bundles[it.second] }
            if (monHit != null) {
                val cfgBytes = bridge.readBytes(remoteBundleDataPath(CONFIG_PKG, monHit.second.fhash))
                val cfgBundle = UnityFsBundle.unpack(cfgBytes)
                val cfgSf = UnityFsBundle.parseSerializedFile(cfgBundle.mainSerializedNode().data)
                val (_, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters") ?: return emptyMap()
                val monsters = ConfigTables.parseMonstersTextAssetRaw(monRaw)
                val map = HashMap<String, Int>(monsters.size)
                val names = HashMap<String, String>(cachedNameMap)
                for (m in monsters.values) {
                    val ps = m.petId.toString()
                    if (m.realId > 0) map[ps] = m.realId
                    if (ps !in names) names[ps] = m.name
                }
                cachedRealIdMap = map
                cachedNameMap = names
            }
        } catch (_: Throwable) {
        }
        return cachedRealIdMap
    }

    /**
     * Parse comma/space/newline-separated pet IDs (incl. hidden/test IDs), resolve `realId`
     * when applicable, download uncached official bundles from Android CDN, verify MD5,
     * and write them into the game's CacheBundleFiles.
     */
    fun cachePetsFromCdn(
        rawPids: String,
        includeHead: Boolean = true,
        includeSkillTimeline: Boolean = true,
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val pids = parsePetIdList(rawPids)
        if (pids.isEmpty()) throw IllegalArgumentException("请输入至少一个纯数字精灵序号（多个可用逗号或空格分隔）")

        val petLm = loadManifest(PET_PKG)
        val headLm = if (includeHead) loadManifest(HEAD_PKG) else null
        val realIdMap = ensureRealIdMapLoaded()

        var downloaded = 0
        var skipped = 0
        val resolved = ArrayList<String>()
        val notFound = ArrayList<String>()

        for ((idx, pid) in pids.withIndex()) {
            onProgress("正在检查/拉取 #${pid}（${idx + 1}/${pids.size}）...")
            var effPid = pid
            var hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(effPid))
            if (hit == null) {
                val rid = realIdMap[pid] ?: 0
                if (rid > 0) {
                    val rHit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(rid.toString()))
                    if (rHit != null) {
                        effPid = rid.toString()
                        hit = rHit
                        resolved.add("#$pid→#$effPid")
                        log("[模型解析] #$pid (${getPetName(pid)}) 复用本体 #$effPid 模型，改为拉取 #$effPid")
                    }
                }
            }

            var matchedAny = false
            val petBundles = LinkedHashMap<String, YooManifest.BundleRecord>()
            if (hit != null) {
                petBundles[hit.second.name] = hit.second
            }
            if (includeSkillTimeline) {
                for (cid in listOf(pid, effPid).distinct()) {
                    for (prefix in listOf(
                        SKILLTIMELINE_SPINE_PREFIX,
                        SKILLTIMELINE_VIDEO_PREFIX,
                        GAME_VIDEO_PREFIX,
                    )) {
                        val b = petLm.parsed.bundles.firstOrNull { it.name == "$prefix$cid" || it.name == "$prefix$cid.bundle" }
                        if (b != null) petBundles[b.name] = b
                    }
                }
            }

            for (b in petBundles.values) {
                matchedAny = true
                if (readBundleBytesOrApk(PET_PKG, b.fhash) != null) {
                    skipped++
                } else {
                    downloadOfficialBundleFromCdn(PET_PKG, b, log)
                    downloaded++
                }
            }

            if (headLm != null) {
                val seenHead = HashSet<String>()
                for (cid in listOf(pid, effPid).distinct()) {
                    val hh = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(cid)) ?: continue
                    val hb = hh.second
                    if (!seenHead.add(hb.name)) continue
                    matchedAny = true
                    if (readBundleBytesOrApk(HEAD_PKG, hb.fhash) != null) {
                        skipped++
                    } else {
                        downloadOfficialBundleFromCdn(HEAD_PKG, hb, log)
                        downloaded++
                    }
                }
            }

            if (!matchedAny) {
                notFound.add("#$pid")
                log("[云端拉取] 跳过 #$pid：PetAnimPackage/DefaultPackage 清单中未找到任何资源")
            }
        }

        try {
            loadCatalog(forceRefresh = true, log = log)
        } catch (_: Throwable) {
        }

        val parts = ArrayList<String>()
        if (downloaded > 0) parts.add("新下载 $downloaded 包")
        if (skipped > 0) parts.add("已存在 $skipped 包")
        if (resolved.isNotEmpty()) parts.add("复用解析 ${resolved.joinToString("/")}")
        if (notFound.isNotEmpty()) parts.add("清单未找到 ${notFound.joinToString("、")}")
        return if (parts.isEmpty()) "处理完成" else parts.joinToString(" · ")
    }

    fun getPetName(pid: String): String = cachedNameMap[pid] ?: "#$pid"

    fun getHeadBitmap(pid: String): Bitmap? {
        val pidS = pid.trim()
        if (!pidS.all { it.isDigit() }) return null
        val cacheFile = File(headCacheDir, "$pidS.png")
        if (cacheFile.isFile) {
            return BitmapFactory.decodeFile(cacheFile.absolutePath)
        }
        return try {
            val headLm = loadManifest(HEAD_PKG)
            val hit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(pidS)) ?: return null
            val dp = remoteBundleDataPath(HEAD_PKG, hit.second.fhash)
            if (!bridge.exists(dp)) return null
            val bundle = UnityFsBundle.unpack(bridge.readBytes(dp))
            val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
            val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name == pidS } ?: return null
            val bmp = UnityFsBundle.decodeTexture2D(bundle, tex)
            FileOutputStream(cacheFile).use { bmp.compress(Bitmap.CompressFormat.PNG, 95, it) }
            bmp
        } catch (_: Throwable) {
            null
        }
    }

    // ------------------------------------------------------------------
    // 2. Free Swap & Dual-Form Swap (+ Head Sync)
    // ------------------------------------------------------------------
    fun swapPets(
        pairs: List<Pair<String, String>>,
        syncHead: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        // Always ensure NewSeer is stopped before updating manifests so it reloads fresh bundles & heads
        try {
            bridge.forceStopGame()
            Thread.sleep(300)
        } catch (_: Throwable) {
        }

        val petLm = loadManifest(PET_PKG)
        val headLm = if (syncHead) loadManifest(HEAD_PKG) else null
        val petUpdates = LinkedHashMap<Int, YooManifest.PatchUpdate>()
        val headBundleCache = LinkedHashMap<String, Pair<YooManifest.BundleRecord, UnityFsBundle.Bundle>>()
        val headModifiedTargets = ArrayList<Triple<String, String, YooManifest.BundleRecord>>()
        val headSkippedReasons = ArrayList<String>()
        val records = loadActiveSwaps()

        val realIdMap = ensureRealIdMapLoaded()

        for ((rawTarget, rawSkin) in pairs) {
            val tPid = cleanPid(rawTarget)
            val sPid = cleanPid(rawSkin)
            val tPath = PET_PREFAB_FMT.format(tPid)

            val tHit = petLm.parsed.findAsset(tPath) ?: run {
                val rid = realIdMap[tPid] ?: 0
                if (rid > 0) {
                    throw IllegalArgumentException(
                        "目标精灵 #$tPid (${getPetName(tPid)}) 在游戏内复用本体 #$rid 的模型（无独立模型包），" +
                            "请将目标设为 #$rid 或前往「多形态改调用」修改。"
                    )
                }
                throw IllegalArgumentException("清单中未找到目标精灵 #$tPid")
            }

            var effSkinPid = sPid
            var sPath = PET_PREFAB_FMT.format(effSkinPid)
            val sHit = petLm.parsed.findAsset(sPath) ?: run {
                val rid = realIdMap[sPid] ?: 0
                val rHit = if (rid > 0) petLm.parsed.findAsset(PET_PREFAB_FMT.format(rid.toString())) else null
                if (rHit != null) {
                    effSkinPid = rid.toString()
                    sPath = PET_PREFAB_FMT.format(effSkinPid)
                    log("[模型解析] 皮肤 #$sPid (${getPetName(sPid)}) 复用本体 #$effSkinPid 模型，已自动解析")
                    rHit
                } else {
                    throw IllegalArgumentException("清单中未找到皮肤精灵 #$sPid")
                }
            }
            val tBundle = tHit.second
            val sBundle = sHit.second

            val tRemote = remoteBundleDataPath(PET_PKG, tBundle.fhash)
            ensureBundleCached(PET_PKG, tBundle, log)

            // Preserve pristine original target bundle before modifying
            val origBak = preserveOriginalBundle(PET_PKG, tBundle.fhash, tRemote)

            // Read source skin bundle (prefer clean backup if source itself was previously modded; auto-download if uncached)
            val cleanSkinSrc = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == sBundle.name }
                ?.backupPath?.let { File(it) }?.takeIf { it.isFile }
            val skinBytes = cleanSkinSrc?.readBytes() ?: ensureBundleCached(PET_PKG, sBundle, log)

            val bundle = UnityFsBundle.unpack(skinBytes)
            UnityFsBundle.rewriteAssetBundleContainerPath(
                bundle = bundle,
                newAssetPathLower = tPath,
                newBundleName = tBundle.name,
            )
            val newBytes = UnityFsBundle.pack(bundle)
            val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, newBytes)
            petUpdates[tBundle.index] = YooManifest.PatchUpdate(tBundle, newHash, newCrc, newSize)
            val swapExtra = JSONObject().apply { put("skinPid", sPid) }.toString()
            upsertRecord(records, PET_PKG, tPid, getPetName(sPid), "swap", tBundle, newHash, origBak, swapExtra)
            log("[模型] #$tPid (${getPetName(tPid)}) ← #$effSkinPid (${getPetName(sPid)}) (${newSize / 1024} KB，已重写独立 CAB 标识)")

            // Optional head sync (with base.apk fallback + transformed/realId fallback + auto-CDN cache)
            if (syncHead && headLm != null) {
                try {
                    val thHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(tPid))
                    val shPidResolved = when {
                        headLm.parsed.findAsset(HEAD_ASSET_FMT.format(sPid)) != null -> sPid
                        effSkinPid != sPid && headLm.parsed.findAsset(HEAD_ASSET_FMT.format(effSkinPid)) != null -> effSkinPid
                        sPid.length == 8 && sPid.startsWith("1140") &&
                            headLm.parsed.findAsset(HEAD_ASSET_FMT.format(sPid.drop(1))) != null -> sPid.drop(1)
                        else -> null
                    }
                    val shHit = shPidResolved?.let { headLm.parsed.findAsset(HEAD_ASSET_FMT.format(it)) }

                    when {
                        thHit == null -> {
                            val r = "清单中无目标 #$tPid 头像"
                            headSkippedReasons.add(r)
                            log("[头像] 跳过 #$tPid：$r")
                        }
                        shHit == null || shPidResolved == null -> {
                            val r = "清单中无皮肤 #$sPid 独立头像"
                            headSkippedReasons.add(r)
                            log("[头像] 跳过 #$tPid：$r")
                        }
                        else -> {
                            val thB = thHit.second
                            val shB = shHit.second
                            val thRemote = remoteBundleDataPath(HEAD_PKG, thB.fhash)

                            val srcHeadBytes = try {
                                ensureBundleCached(HEAD_PKG, shB, log)
                            } catch (_: Throwable) {
                                null
                            }
                            val tgtHeadBytes = if (thB.name in headBundleCache) null else try {
                                ensureBundleCached(HEAD_PKG, thB, log)
                            } catch (_: Throwable) {
                                null
                            }

                            if (srcHeadBytes == null) {
                                val r = "缺少皮肤头像包 ${shB.name}（请先在游戏皮肤/图鉴页查看一次 #$sPid）"
                                headSkippedReasons.add(r)
                                log("[头像] 跳过 #$tPid：$r")
                            } else if (thB.name !in headBundleCache && tgtHeadBytes == null) {
                                val r = "缺少目标头像包 ${thB.name}（请先在游戏背包查看一次 #$tPid）"
                                headSkippedReasons.add(r)
                                log("[头像] 跳过 #$tPid：$r")
                            } else {
                                preserveOriginalBundle(HEAD_PKG, thB.fhash, thRemote)
                                val srcHeadBundle = UnityFsBundle.unpack(srcHeadBytes)
                                val srcSf = UnityFsBundle.parseSerializedFile(srcHeadBundle.mainSerializedNode().data)
                                val srcTex = UnityFsBundle.listTexture2Ds(srcSf).firstOrNull { it.name == shPidResolved }
                                if (srcTex == null) {
                                    val r = "皮肤头像包中未找到纹理 $shPidResolved"
                                    headSkippedReasons.add(r)
                                    log("[头像] 跳过 #$tPid：$r")
                                } else {
                                    val srcBmp = UnityFsBundle.decodeTexture2D(srcHeadBundle, srcTex)
                                    val entry = headBundleCache.getOrPut(thB.name) {
                                        thB to UnityFsBundle.unpack(tgtHeadBytes!!)
                                    }
                                    UnityFsBundle.patchTexture2D(entry.second, tPid, srcBmp, astcQuality = 20.0f)
                                    srcBmp.recycle()
                                    headModifiedTargets.add(Triple(tPid, getPetName(sPid), thB))
                                    File(headCacheDir, "$tPid.png").delete()
                                    log("[头像] #$tPid 头像已同步 ← #$shPidResolved (${shB.name} -> ${thB.name})")
                                }
                            }
                        }
                    }
                } catch (e: Throwable) {
                    val r = e.message ?: e.javaClass.simpleName
                    headSkippedReasons.add(r)
                    log("[头像] 跳过 #$tPid 头像同步：$r")
                }
            }
        }

        commitManifestUpdates(petLm, petUpdates.values.toList())
        log("[清单] PetAnimPackage 清单已更新")

        if (headLm != null && headBundleCache.isNotEmpty()) {
            val headUpdates = ArrayList<YooManifest.PatchUpdate>()
            val newHashByBundle = HashMap<String, String>()
            for ((bname, pair) in headBundleCache) {
                val (hb, uBundle) = pair
                val packed = UnityFsBundle.pack(uBundle)
                val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
                headUpdates.add(YooManifest.PatchUpdate(hb, nh, nc, ns))
                newHashByBundle[bname] = nh
            }
            for ((tPid, skinLbl, hb) in headModifiedTargets) {
                val bakFile = File(backupDir, "$HEAD_PKG/${hb.fhash.take(2)}/${hb.fhash}/__data")
                upsertRecord(records, HEAD_PKG, tPid, skinLbl, "swap", hb, newHashByBundle[hb.name]!!, bakFile)
            }
            commitManifestUpdates(headLm, headUpdates)
            log("[清单] DefaultPackage 头像清单已更新（共 ${headModifiedTargets.size} 个头像）")
        }

        saveActiveSwaps(records)
        if (!syncHead) {
            "换肤完成（共 ${pairs.size} 项，仅替换模型），重新打开赛尔号即可生效！"
        } else if (headModifiedTargets.isNotEmpty() && headSkippedReasons.isEmpty()) {
            "换肤完成（模型 + 头像均已同步），重新打开赛尔号即可生效！"
        } else if (headModifiedTargets.isNotEmpty()) {
            "换肤完成（已同步 ${headModifiedTargets.size} 个头像，部分跳过见日志），重开游戏生效！"
        } else {
            val reason = headSkippedReasons.firstOrNull() ?: "头像包未就绪"
            "模型已生效！但头像未同步：$reason"
        }
    }

    // ------------------------------------------------------------------
    // 3. Built-in Author-Made Skins (East-Hui, Gaia, Yingzheng Nailong!)
    // ------------------------------------------------------------------
    fun listBuiltinSkins(): List<BuiltinSkinItem> {
        val raw = context.assets.open("builtin_skins/catalog.json").bufferedReader().use { it.readText() }
        val arr = JSONArray(raw)
        val cachedPids = HashSet<String>()
        if (bridge.mode != StorageBridge.Mode.NONE && bridge.isGameInstalledAndValid()) {
            try {
                val petLm = loadManifest(PET_PKG)
                val hashes = bridge.listCachedBundleHashes(PET_PKG)
                for ((ap, bid) in petLm.parsed.assets) {
                    if (petLm.parsed.bundles[bid].fhash in hashes && ap.lowercase().startsWith("assets/pets/")) {
                        cachedPids.add(ap.substringAfterLast('/').substringBefore('.'))
                    }
                }
            } catch (_: Throwable) {
            }
        }
        val list = ArrayList<BuiltinSkinItem>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val tagsArr = o.optJSONArray("tags")
            val tags = mutableListOf<String>()
            if (tagsArr != null) {
                for (j in 0 until tagsArr.length()) tags.add(tagsArr.getString(j))
            }
            val pid = o.getString("pid")
            list.add(
                BuiltinSkinItem(
                    id = o.getString("id"),
                    pid = pid,
                    title = o.getString("title"),
                    petName = o.getString("pet_name"),
                    author = o.optString("author", "作者自制"),
                    tags = tags,
                    desc = o.optString("desc", ""),
                    texName = o.getString("tex_name"),
                    patchCount = o.optInt("patch_count", 0),
                    cached = pid in cachedPids,
                )
            )
        }
        return list
    }

    fun applyBuiltinSkin(
        skinId: String,
        syncHead: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(500)
        }

        val manifestRaw = context.assets.open("builtin_skins/$skinId/manifest.json")
            .bufferedReader().use { it.readText() }
        val manifest = JSONObject(manifestRaw)
        val pid = manifest.getString("pid")
        val title = manifest.getString("title")
        val texName = manifest.getString("tex_name")
        val patches = manifest.getJSONArray("patches")

        val petLm = loadManifest(PET_PKG)
        val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pid))
            ?: throw IllegalArgumentException("清单中未找到精灵 #$pid")
        val tBundle = hit.second
        val tRemote = remoteBundleDataPath(PET_PKG, tBundle.fhash)
        if (!bridge.exists(tRemote)) {
            throw IllegalStateException("本地未缓存精灵 #$pid，请先在赛尔号图鉴里点开查看一次该精灵后再应用！")
        }

        val records = loadActiveSwaps()
        val origBak = preserveOriginalBundle(PET_PKG, tBundle.fhash, tRemote)
        // Always stamp delta patches onto pristine official backup so repeated applies stay 100% lossless!
        val pristineFile = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == tBundle.name }
            ?.backupPath?.let { File(it) }?.takeIf { it.isFile } ?: origBak

        log("[作者自制] 正在解包 #$pid 官方原包并解码 ASTC 贴图...")
        val bundle = UnityFsBundle.unpack(pristineFile.readBytes())
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull { it.name == texName }
            ?: UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            ?: throw IllegalStateException("未在模型包中找到 Texture2D 贴图")

        val atlasBmp = UnityFsBundle.decodeTexture2D(bundle, tex)
        val mutableAtlas = atlasBmp.copy(Bitmap.Config.ARGB_8888, true)
        atlasBmp.recycle()

        log("[作者自制] 正在无损合成 ${patches.length()} 个奶龙部件至 ${tex.width}×${tex.height} 图集...")
        val canvas = Canvas(mutableAtlas)
        val clearPaint = android.graphics.Paint().apply {
            xfermode = PorterDuffXfermode(PorterDuff.Mode.CLEAR)
        }
        val opts = BitmapFactory.Options().apply { inPremultiplied = true }

        for (i in 0 until patches.length()) {
            val po = patches.getJSONObject(i)
            val pFile = po.getString("file")
            val rectArr = po.getJSONArray("rect")
            val x0 = rectArr.getInt(0)
            val y0 = rectArr.getInt(1)
            val x1 = rectArr.getInt(2)
            val y1 = rectArr.getInt(3)
            val dstRect = Rect(x0, y0, x1, y1)

            // Clear target UV box first so transparent pixels erase original artwork cleanly
            canvas.drawRect(dstRect, clearPaint)

            context.assets.open("builtin_skins/$skinId/patches/$pFile").use { ins ->
                val partBmp = BitmapFactory.decodeStream(ins, null, opts)
                    ?: throw IllegalStateException("无法读取内置部件: $pFile")
                canvas.drawBitmap(partBmp, null, dstRect, null)
                partBmp.recycle()
            }
        }

        log("[作者自制] 正在多核回编 ASTC_5x5 高清纹理并封装 UnityFS...")
        UnityFsBundle.patchTexture2D(bundle, tex.name, mutableAtlas, astcQuality = 10.0f)
        mutableAtlas.recycle()

        val packed = UnityFsBundle.pack(bundle)
        val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, packed)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(tBundle, newHash, newCrc, newSize)))
        upsertRecord(records, PET_PKG, pid, title, "builtin", tBundle, newHash, origBak)
        log("[模型] 「$title」(#$pid) 已写入 (${newSize / 1024} KB)")

        var headDone = false
        if (syncHead) {
            try {
                context.assets.open("builtin_skins/$skinId/head.png").use { ins ->
                    val headBmp = BitmapFactory.decodeStream(ins)
                    if (headBmp != null) {
                        injectHeadInternal(pid, headBmp, title, "builtin", records, log)
                        headBmp.recycle()
                        headDone = true
                    }
                }
            } catch (e: Throwable) {
                log("[头像] 跳过专属头像写入：${e.message}")
            }
        }

        saveActiveSwaps(records)
        "「$title」已一键生效（${if (headDone) "模型 + 专属头像" else "仅模型"}），打开赛尔号即可查看！"
    }

    // ------------------------------------------------------------------
    // 4. Custom Head Injection & Custom Atlas Recolor Import
    // ------------------------------------------------------------------
    fun injectCustomHead(targetPid: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pid = cleanPid(targetPid)
        val records = loadActiveSwaps()
        injectHeadInternal(pid, bitmap, "自定义头像", "custom_head", records, log)
        saveActiveSwaps(records)
        "精灵 #$pid 自定义 200×200 头像已写入，重启游戏生效！"
    }

    private fun injectHeadInternal(
        pid: String,
        bitmap: Bitmap,
        label: String,
        kind: String,
        records: MutableList<ActiveSwapRecord>,
        log: (String) -> Unit,
    ) {
        val headLm = loadManifest(HEAD_PKG)
        val hit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(pid))
            ?: throw IllegalArgumentException("未在 DefaultPackage 中找到精灵 #$pid 的头像资源")
        val hb = hit.second
        val hRemote = remoteBundleDataPath(HEAD_PKG, hb.fhash)
        val rawHeadBytes = readBundleBytesOrApk(HEAD_PKG, hb.fhash)
            ?: throw IllegalStateException("本地未缓存精灵 #$pid 所在头像包，请先在游戏图鉴中浏览一次")
        val bak = preserveOriginalBundle(HEAD_PKG, hb.fhash, hRemote)
        val bundle = UnityFsBundle.unpack(rawHeadBytes)
        UnityFsBundle.patchTexture2D(bundle, pid, bitmap, astcQuality = 20.0f)
        val packed = UnityFsBundle.pack(bundle)
        val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
        commitManifestUpdates(headLm, listOf(YooManifest.PatchUpdate(hb, nh, nc, ns)))
        upsertRecord(records, HEAD_PKG, pid, label, kind, hb, nh, bak)
        File(headCacheDir, "$pid.png").delete()
        log("[头像] #$pid 专属头像已写入 DefaultPackage (${ns / 1024} KB)")
    }

    fun applyCustomAtlas(targetPid: String, bitmap: Bitmap, log: (String) -> Unit = {}): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val pid = cleanPid(targetPid)
        val petLm = loadManifest(PET_PKG)
        val hit = petLm.parsed.findAsset(PET_PREFAB_FMT.format(pid))
            ?: throw IllegalArgumentException("清单中未找到精灵 #$pid")
        val tb = hit.second
        val tRemote = remoteBundleDataPath(PET_PKG, tb.fhash)
        if (!bridge.exists(tRemote)) {
            throw IllegalStateException("本地未缓存精灵 #$pid，请先在游戏图鉴查看一次")
        }
        val records = loadActiveSwaps()
        val origBak = preserveOriginalBundle(PET_PKG, tb.fhash, tRemote)
        val pristine = records.firstOrNull { it.pkg == PET_PKG && it.bundleName == tb.name }
            ?.backupPath?.let { File(it) }?.takeIf { it.isFile } ?: origBak

        val bundle = UnityFsBundle.unpack(pristine.readBytes())
        val sf = UnityFsBundle.parseSerializedFile(bundle.mainSerializedNode().data)
        val tex = UnityFsBundle.listTexture2Ds(sf).firstOrNull()
            ?: throw IllegalStateException("模型包中未找到 Texture2D 贴图")

        log("[自制图集] 正在将图片编码为 ${tex.width}×${tex.height} ASTC 并回填 #$pid...")
        UnityFsBundle.patchTexture2D(bundle, tex.name, bitmap, astcQuality = 10.0f)
        val packed = UnityFsBundle.pack(bundle)
        val (nh, nc, ns) = writePatchedCacheBundle(PET_PKG, packed)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(tb, nh, nc, ns)))
        upsertRecord(records, PET_PKG, pid, "自定义图集", "recolor", tb, nh, origBak)
        saveActiveSwaps(records)
        log("[自制图集] #$pid 回填完成 (${ns / 1024} KB)")
        "精灵 #$pid 自定义图集已回填进游戏，重启游戏生效！"
    }

    // ------------------------------------------------------------------
    // 5. Skill/Entrance Videos: List, Lossless Speed-Up, Timeline Sync & Replace
    // ------------------------------------------------------------------
    private fun findPetVideoBundle(petLm: LoadedManifest, pidS: String): Pair<YooManifest.BundleRecord, String>? {
        petLm.parsed.bundleByName["$SKILLTIMELINE_VIDEO_PREFIX$pidS"]?.let { return it to "skilltimeline" }
        petLm.parsed.bundleByName["$GAME_VIDEO_PREFIX$pidS"]?.let { return it to "game_video" }
        return null
    }

    private fun readVideoSpeedFromRecords(records: List<ActiveSwapRecord>, pidS: String): Double {
        for (r in records) {
            if (r.kind == "pet_video" && r.targetPid == pidS) {
                val spd = parseExtraJson(r.extraJson).optDouble("speed", 0.0)
                if (spd > 0.0) return spd
            }
        }
        return 1.0
    }

    fun listAllPetVideos(): List<PetVideoItem> {
        val petLm = loadManifest(PET_PKG)
        val petCached = bridge.listCachedBundleHashes(PET_PKG)
        val defLm = try { loadManifest(HEAD_PKG) } catch (_: Throwable) { null }
        val defCached = try { bridge.listCachedBundleHashes(HEAD_PKG) } catch (_: Throwable) { emptySet() }
        val records = loadActiveSwaps()

        val activeByPid = records.filter { it.kind == "pet_video" }.groupBy { it.targetPid }
        val items = ArrayList<PetVideoItem>()
        for (b in petLm.parsed.bundles) {
            val (pidS, vKind) = when {
                b.name.startsWith(SKILLTIMELINE_VIDEO_PREFIX) ->
                    b.name.removePrefix(SKILLTIMELINE_VIDEO_PREFIX) to "skilltimeline"
                b.name.startsWith(GAME_VIDEO_PREFIX) ->
                    b.name.removePrefix(GAME_VIDEO_PREFIX) to "game_video"
                else -> continue
            }
            if (pidS.isEmpty() || !pidS.all { it.isDigit() } || (pidS.toIntOrNull() ?: 0) <= 0) continue
            val isCached = b.fhash in petCached
            val shareBundle = defLm?.parsed?.bundleByName?.get(SHARE_SKILLTIMELINE_VIDEO_FMT.format(pidS))
            val isShareCached = shareBundle != null && shareBundle.fhash in defCached
            val tlBundle = defLm?.parsed?.bundleByName?.get("skilltimeline_timelines_$pidS")
            val hasTimeline = tlBundle != null && tlBundle.fhash in defCached
            val meta = try {
                val cacheKey = when {
                    isCached -> b.fhash
                    isShareCached && shareBundle != null -> shareBundle.fhash
                    else -> null
                }
                if (cacheKey != null) {
                    videoMetaCache[cacheKey] ?: run {
                        val raw = when {
                            isCached -> bridge.readBytes(remoteBundleDataPath(PET_PKG, b.fhash))
                            isShareCached && shareBundle != null -> bridge.readBytes(remoteBundleDataPath(HEAD_PKG, shareBundle.fhash))
                            else -> null
                        }
                        val parsed = raw?.let { SkillTimelinePatcher.readFirstVideoClipMeta(UnityFsBundle.unpack(it)) }
                        if (parsed != null) videoMetaCache[cacheKey] = parsed
                        parsed
                    }
                } else {
                    null
                }
            } catch (_: Throwable) {
                null
            }
            val recs = activeByPid[pidS].orEmpty()
            val curSpeed = readVideoSpeedFromRecords(recs, pidS)
            val isReencoded = recs.any { parseExtraJson(it.extraJson).optBoolean("reencoded", false) }
            val displayName = cachedNameMap[pidS]
                ?: if (pidS == "2900871") "直至烈阳升起·帝皇之戎（变形后）" else "精灵 #$pidS"
            items.add(
                PetVideoItem(
                    pid = pidS,
                    name = displayName,
                    bundleName = b.name,
                    kind = vKind,
                    cached = isCached,
                    shareCached = isShareCached,
                    hasTimeline = hasTimeline,
                    isModified = recs.isNotEmpty(),
                    speed = curSpeed,
                    width = meta?.width ?: 0,
                    height = meta?.height ?: 0,
                    fps = meta?.fps ?: 0.0,
                    durationSec = meta?.durationSec ?: 0.0,
                    sizeBytes = meta?.sizeBytes ?: b.fsize,
                    reencoded = isReencoded,
                )
            )
        }
        items.sortWith(compareBy({ if (it.kind == "skilltimeline") 0 else 1 }, { it.pid.toLongOrNull() ?: 0L }))
        return items
    }

    fun cachePetVideoFromCdn(pid: String, log: (String) -> Unit = {}): String = synchronized(lock) {
        val pidS = cleanPid(pid)
        val petLm = loadManifest(PET_PKG)
        val (vb, _) = findPetVideoBundle(petLm, pidS)
            ?: throw IllegalArgumentException("精灵 #$pidS 没有配套的技能演出视频包")
        val vRemote = remoteBundleDataPath(PET_PKG, vb.fhash)
        if (bridge.exists(vRemote)) {
            return "精灵 #$pidS 视频包已存在本地缓存，无需重复下载。"
        }
        val bytes = downloadOfficialBundleFromCdn(PET_PKG, vb, log)
        "已成功拉取精灵 #$pidS 官方视频包（${bytes.size / (1024 * 1024)} MB，MD5 校验通过）！"
    }

    fun setPetVideoSpeed(
        pid: String,
        speed: Double,
        syncTimeline: Boolean = true,
        reencodeSmooth: Boolean = true,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val pidS = cleanPid(pid)
        val spd = Math.round(speed * 1000.0) / 1000.0
        require(spd in 0.25..10.0) { "倍速范围须在 0.25x ~ 10x 之间，收到: $spd" }
        if (kotlin.math.abs(spd - 1.0) < 1e-3) {
            return restorePetVideo(pidS, log)
        }

        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }

        val petLm = loadManifest(PET_PKG)
        val (vb, vKind) = findPetVideoBundle(petLm, pidS)
            ?: throw IllegalArgumentException("精灵 #$pidS 没有配套的技能演出视频包")
        val vRemote = remoteBundleDataPath(PET_PKG, vb.fhash)
        val defLm = try { loadManifest(HEAD_PKG) } catch (_: Throwable) { null }
        val shareName = SHARE_SKILLTIMELINE_VIDEO_FMT.format(pidS)
        val shareB = defLm?.parsed?.bundleByName?.get(shareName)
        val shareAvailable = shareB != null && bridge.exists(remoteBundleDataPath(HEAD_PKG, shareB.fhash))

        val records = loadActiveSwaps()
        val spdLbl = if (spd == spd.toInt().toDouble()) "倍速 ${spd.toInt()}x" else "倍速 ${spd}x"
        var petDone = false
        var shareDone = false
        var tlPatched = 0
        var displayDur = 0.0
        var audioMutedAny = false
        var usedReencode = false
        var transcodeFailReason: String? = null

        // Cache single transcode result so PetAnimPackage + DefaultPackage share video reuse the exact same MP4
        var cachedPreEncoded: SkillTimelinePatcher.PreEncodedVideo? = null
        var transcodeAttempted = false
        val preEncodedProvider: ((ByteArray, Double) -> SkillTimelinePatcher.PreEncodedVideo?)? =
            if (!reencodeSmooth) {
                null
            } else {
                { rawMp4, s ->
                    if (!transcodeAttempted) {
                        transcodeAttempted = true
                        cachedPreEncoded = try {
                            val tr = AndroidVideoTranscoder.transcodeSpeed(context.cacheDir, rawMp4, s)
                            log("[流畅重编码] #$pidS 已转码为 ${tr.width}×${tr.height}@${tr.fps.toInt()}fps (${tr.frameCount}帧，${tr.durationSec}s，${tr.bytes.size / 1024} KB)")
                            usedReencode = true
                            SkillTimelinePatcher.PreEncodedVideo(
                                mp4Bytes = tr.bytes,
                                width = tr.width,
                                height = tr.height,
                                fps = tr.fps,
                                frameCount = tr.frameCount,
                                durationSec = tr.durationSec,
                            )
                        } catch (e: Throwable) {
                            transcodeFailReason = e.message ?: e.javaClass.simpleName
                            android.util.Log.w("SeerSkinEngine", "transcode #$pidS failed: $transcodeFailReason", e)
                            log("[流畅重编码] #$pidS 转码失败，自动降级为无损改头：$transcodeFailReason")
                            null
                        }
                    }
                    cachedPreEncoded
                }
            }

        // 1. PetAnimPackage video bundle (auto-fetch from official Android CDN if not yet cached)
        val existingVid = records.firstOrNull {
            it.pkg == PET_PKG && it.bundleName == vb.name && it.kind == "pet_video"
        }
        val origBytesFromPet = try {
            val bakFile = existingVid?.backupPath?.let { File(it) }?.takeIf { it.isFile }
            if (bakFile != null) {
                bakFile.readBytes()
            } else {
                val downloaded = ensureBundleCached(PET_PKG, vb, log)
                preserveOriginalBundle(PET_PKG, vb.fhash, vRemote)
                downloaded
            }
        } catch (e: Throwable) {
            if (shareAvailable) {
                log("[演出倍速] 拉取 PetAnimPackage/${vb.name} 失败，继续处理已缓存的 DefaultPackage 共享视频包：${e.message}")
                null
            } else {
                throw IllegalStateException("未缓存且无法从官服 CDN 拉取精灵 #$pidS 视频包（${vb.name}）：${e.message}")
            }
        }

        if (origBytesFromPet != null) {
            val origBak = existingVid?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                ?: preserveOriginalBundle(PET_PKG, vb.fhash, vRemote)
            val vRes = SkillTimelinePatcher.patchVideoBundleSpeed(origBytesFromPet, spd, preEncodedProvider)
            val (newHash, newCrc, newSize) = writePatchedCacheBundle(PET_PKG, vRes.bundleBytes)
            commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(vb, newHash, newCrc, newSize)))
            val vidExtra = JSONObject().apply {
                put("speed", spd)
                put("syncTimeline", syncTimeline)
                put("reencodeSmooth", reencodeSmooth)
                put("reencoded", usedReencode)
                put("clipName", vRes.clipName)
                put("videoKind", vKind)
                put("audioMuted", vRes.audioMuted)
            }.toString()
            upsertRecord(records, PET_PKG, pidS, spdLbl, "pet_video", vb, newHash, origBak, vidExtra)
            petDone = true
            displayDur = vRes.durationSec
            audioMutedAny = audioMutedAny || vRes.audioMuted
        }

        // 2. DefaultPackage atomic update: share video bundle + SkillTimeline timeline bundle
        if (defLm != null) {
            val defUpdates = ArrayList<YooManifest.PatchUpdate>()

            if (shareB != null) {
                try {
                    val shareRemote = remoteBundleDataPath(HEAD_PKG, shareB.fhash)
                    val exShare = records.firstOrNull {
                        it.pkg == HEAD_PKG && it.bundleName == shareName && it.kind == "pet_video"
                    }
                    val shareBakFile = exShare?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                    val shareOrigBytes = shareBakFile?.readBytes() ?: readBundleBytesOrApk(HEAD_PKG, shareB.fhash)
                    if (shareOrigBytes != null) {
                        val shareBak = shareBakFile ?: preserveOriginalBundle(HEAD_PKG, shareB.fhash, shareRemote)
                        val sRes = SkillTimelinePatcher.patchVideoBundleSpeed(shareOrigBytes, spd, preEncodedProvider)
                        val (shHash, shCrc, shSize) = writePatchedCacheBundle(HEAD_PKG, sRes.bundleBytes)
                        defUpdates.add(YooManifest.PatchUpdate(shareB, shHash, shCrc, shSize))
                        val shExtra = JSONObject().apply {
                            put("speed", spd)
                            put("syncTimeline", syncTimeline)
                            put("reencodeSmooth", reencodeSmooth)
                            put("reencoded", usedReencode)
                            put("clipName", sRes.clipName)
                            put("videoKind", "share_skilltimeline")
                            put("audioMuted", sRes.audioMuted)
                        }.toString()
                        upsertRecord(records, HEAD_PKG, pidS, spdLbl, "pet_video", shareB, shHash, shareBak, shExtra)
                        shareDone = true
                        if (displayDur <= 0.0) displayDur = sRes.durationSec
                        audioMutedAny = audioMutedAny || sRes.audioMuted
                    }
                } catch (e: Throwable) {
                    log("[共享视频加速] 跳过精灵 #$pidS 共享视频包：${e.message}")
                }
            }

            if (syncTimeline) {
                try {
                    val tlName = "skilltimeline_timelines_$pidS"
                    val tlB = defLm.parsed.bundleByName[tlName]
                    if (tlB != null) {
                        val tlRemote = remoteBundleDataPath(HEAD_PKG, tlB.fhash)
                        val exTl = records.firstOrNull {
                            it.pkg == HEAD_PKG && it.bundleName == tlName && it.kind == "pet_video"
                        }
                        val tlBakFile = exTl?.backupPath?.let { File(it) }?.takeIf { it.isFile }
                        val tlOrigBytes = tlBakFile?.readBytes() ?: readBundleBytesOrApk(HEAD_PKG, tlB.fhash)
                        if (tlOrigBytes != null) {
                            val tlOrigBak = tlBakFile ?: preserveOriginalBundle(HEAD_PKG, tlB.fhash, tlRemote)
                            val (newTlBytes, cnt) = SkillTimelinePatcher.patchSkillTimelineSpeed(tlOrigBytes, spd)
                            if (cnt > 0) {
                                tlPatched = cnt
                                val (th, tc, tsz) = writePatchedCacheBundle(HEAD_PKG, newTlBytes)
                                defUpdates.add(YooManifest.PatchUpdate(tlB, th, tc, tsz))
                                val tlExtra = JSONObject().apply {
                                    put("speed", spd)
                                    put("syncTimeline", true)
                                    put("tlPatched", cnt)
                                }.toString()
                                upsertRecord(records, HEAD_PKG, pidS, spdLbl, "pet_video", tlB, th, tlOrigBak, tlExtra)
                            }
                        }
                    }
                } catch (e: Throwable) {
                    log("[时间轴加速] 跳过精灵 #$pidS 时间轴同步：${e.message}")
                }
            }

            if (defUpdates.isNotEmpty()) {
                commitManifestUpdates(defLm, defUpdates)
            }
        }

        if (!petDone && !shareDone) {
            throw IllegalStateException("精灵 #$pidS 未能成功处理任何视频包")
        }

        saveActiveSwaps(records)
        val msg = "精灵 #$pidS 已调至 $spdLbl（约 ${displayDur}s" +
            when {
                usedReencode -> "，720p30 流畅重编码"
                reencodeSmooth && transcodeFailReason != null -> "，转码失败已降级无损改头（$transcodeFailReason）"
                else -> ""
            } +
            (if (shareDone) "，含共享视频包" else "") +
            (if (audioMutedAny) "，已静音防错位" else "") +
            (if (tlPatched > 0) "，已同步加速 $tlPatched 条时间轴与录制轨道" else "") +
            "）"
        log("[演出倍速] $msg")
        return msg
    }

    fun upgradeLegacySpeedVideos(
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String {
        val legacy = listAllPetVideos().filter {
            it.isModified && kotlin.math.abs(it.speed - 1.0) >= 1e-3 && !it.reencoded
        }
        if (legacy.isEmpty()) return "当前没有需要升级的旧版无损改头视频！"
        var okReenc = 0
        var failCount = 0
        for ((idx, item) in legacy.withIndex()) {
            onProgress("正在升级流畅重编码 (${idx + 1}/${legacy.size}) ${item.name} #${item.pid}...")
            try {
                val res = setPetVideoSpeed(item.pid, item.speed, syncTimeline = true, reencodeSmooth = true, log = log)
                if (res.contains("720p30 流畅重编码")) okReenc++ else failCount++
            } catch (e: Throwable) {
                failCount++
                log("[升级失败] #${item.pid}：${e.message}")
            }
        }
        return if (failCount == 0) {
            "已将全部 $okReenc 支旧版无损视频升级为 720p·30fps 流畅重编码！"
        } else {
            "流畅重编码升级完成：成功 $okReenc / ${legacy.size} 支（失败/降级 $failCount 支，请查看日志）"
        }
    }

    fun setAllPetVideosSpeed(
        speed: Double,
        syncTimeline: Boolean = true,
        reencodeSmooth: Boolean = true,
        onProgress: (String) -> Unit = {},
        log: (String) -> Unit = {},
    ): String {
        val list = listAllPetVideos()
        if (list.isEmpty()) return "清单中未找到任何技能演出视频。"
        if (kotlin.math.abs(speed - 1.0) < 1e-3) {
            val modded = list.filter { it.isModified }
            if (modded.isEmpty()) return "当前没有需要恢复原速的演出视频。"
            var okCount = 0
            for ((idx, item) in modded.withIndex()) {
                onProgress("正在还原 (${idx + 1}/${modded.size}) ${item.name} #${item.pid}...")
                restorePetVideo(item.pid, log)
                okCount++
            }
            return "已将全部 $okCount 支已修改演出视频恢复 1x 原速！"
        }
        var okCount = 0
        var failCount = 0
        val actionWord = if (reencodeSmooth) "正在流畅转码" else "正在处理"
        for ((idx, item) in list.withIndex()) {
            onProgress("$actionWord (${idx + 1}/${list.size}) ${item.name} #${item.pid}...")
            try {
                setPetVideoSpeed(item.pid, speed, syncTimeline = syncTimeline, reencodeSmooth = reencodeSmooth, log = log)
                okCount++
            } catch (e: Throwable) {
                failCount++
                log("[演出倍速] 跳过 #${item.pid}：${e.message}")
            }
        }
        val spdText = if (speed == speed.toInt().toDouble()) speed.toInt().toString() else speed.toString()
        return if (failCount == 0) {
            "已将全部 $okCount 支演出视频调至 ${spdText}x 倍速！"
        } else {
            "已将 $okCount / ${list.size} 支演出视频调至 ${spdText}x 倍速（跳过 $failCount 支，详见日志）"
        }
    }

    fun replacePetVideoMp4(
        pid: String,
        mp4Bytes: ByteArray,
        sourceLabel: String = "自定义视频.mp4",
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        val pidS = cleanPid(pid)
        require(Mp4SpeedPatcher.isValidMp4(mp4Bytes)) { "所选文件不是有效的 MP4 视频（缺少 ftyp 头）" }
        if (bridge.isGameRunning()) {
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val petLm = loadManifest(PET_PKG)
        val (vb, vKind) = findPetVideoBundle(petLm, pidS)
            ?: throw IllegalArgumentException("精灵 #$pidS 没有配套的技能演出视频包")
        val vRemote = remoteBundleDataPath(PET_PKG, vb.fhash)
        val records = loadActiveSwaps()

        val curPetBytes = ensureBundleCached(PET_PKG, vb, log)
        val origBak = preserveOriginalBundle(PET_PKG, vb.fhash, vRemote)
        val rep = SkillTimelinePatcher.replaceVideoBundleMp4(curPetBytes, mp4Bytes)
        val (nh, nc, ns) = writePatchedCacheBundle(PET_PKG, rep.bundleBytes)
        commitManifestUpdates(petLm, listOf(YooManifest.PatchUpdate(vb, nh, nc, ns)))

        val extra = JSONObject().apply {
            put("clipName", rep.clipName)
            put("videoKind", vKind)
            put("sourceLabel", sourceLabel)
        }.toString()
        upsertRecord(records, PET_PKG, pidS, sourceLabel, "pet_video", vb, nh, origBak, extra)

        var shareReplaced = false
        try {
            val defLm = loadManifest(HEAD_PKG)
            val shareName = SHARE_SKILLTIMELINE_VIDEO_FMT.format(pidS)
            val shareB = defLm.parsed.bundleByName[shareName]
            if (shareB != null) {
                val shareBytes = readBundleBytesOrApk(HEAD_PKG, shareB.fhash)
                if (shareBytes != null) {
                    val shareBak = preserveOriginalBundle(HEAD_PKG, shareB.fhash, remoteBundleDataPath(HEAD_PKG, shareB.fhash))
                    val sRep = SkillTimelinePatcher.replaceVideoBundleMp4(shareBytes, mp4Bytes)
                    val (shHash, shCrc, shSize) = writePatchedCacheBundle(HEAD_PKG, sRep.bundleBytes)
                    commitManifestUpdates(defLm, listOf(YooManifest.PatchUpdate(shareB, shHash, shCrc, shSize)))
                    val shExtra = JSONObject().apply {
                        put("clipName", sRep.clipName)
                        put("videoKind", "share_skilltimeline")
                        put("sourceLabel", sourceLabel)
                    }.toString()
                    upsertRecord(records, HEAD_PKG, pidS, sourceLabel, "pet_video", shareB, shHash, shareBak, shExtra)
                    shareReplaced = true
                }
            }
        } catch (e: Throwable) {
            log("[演出视频替换] 跳过精灵 #$pidS 共享视频包替换：${e.message}")
        }

        saveActiveSwaps(records)
        log("[演出视频替换] #$pidS (${vb.name}/${rep.clipName}${if (shareReplaced) " + 共享包" else ""}) ← $sourceLabel (${mp4Bytes.size / 1024} KB)")
        "精灵 #$pidS 演出视频已替换为「$sourceLabel」${if (shareReplaced) "（含共享视频包）" else ""}，重启游戏生效！"
    }

    fun restorePetVideo(pid: String, log: (String) -> Unit = {}): String =
        restore(onlyPid = cleanPid(pid), onlyVideo = true, log = log)

    // ------------------------------------------------------------------
    // 6. Special Call Swap (ConfigPackage monsters.bytes + pet_skin_poly + atomic Effects aliases)
    // ------------------------------------------------------------------
    fun applyPreset4950To1400871(log: (String) -> Unit = {}): String = installSpecialCall(
        targetPid = "4950",
        realId = "1400871",
        transformId = "2900871",
        polyUpdates = mapOf(1 to "2900871"),
        headPairs = listOf("4950" to "1400871", "290004950" to "2900871"),
        presetLabel = "帝皇之戎跨架构→1400871",
        log = log,
    )

    fun installSpecialCall(
        targetPid: String,
        realId: String,
        transformId: String? = null,
        extraMonsterIds: List<String> = emptyList(),
        polyUpdates: Map<Int, String> = emptyMap(),
        headPairs: List<Pair<String, String>> = emptyList(),
        presetLabel: String = "",
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 检测到赛尔号正在运行，正在自动安全停止游戏...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }

        val tPid = cleanPid(targetPid).toInt()
        val rId = cleanPid(realId).toInt()
        val trId = transformId?.trim()?.takeIf { it.isNotEmpty() }?.let { cleanPid(it).toInt() }

        val cfgLm = loadManifest(CONFIG_PKG)
        val cfgHit = cfgLm.parsed.findAsset(CONFIG_MONSTERS_PATH)
            ?: cfgLm.parsed.assets.firstOrNull { it.first.lowercase().endsWith("/monsters.bytes") }
                ?.let { it.first to cfgLm.parsed.bundles[it.second] }
            ?: throw IllegalStateException("ConfigPackage 中未找到 monsters.bytes")
        val cfgBundle = cfgHit.second
        val cfgRemote = remoteBundleDataPath(CONFIG_PKG, cfgBundle.fhash)
        val cfgBytes = readBundleBytesOrApk(CONFIG_PKG, cfgBundle.fhash)
            ?: throw IllegalStateException("本地缺少 ConfigPackage 缓存文件")
        val origCfgBak = preserveOriginalBundle(CONFIG_PKG, cfgBundle.fhash, cfgRemote)

        val uCfg = UnityFsBundle.unpack(cfgBytes)
        val cfgMain = uCfg.mainSerializedNode()
        val cfgSf = UnityFsBundle.parseSerializedFile(cfgMain.data)
        val replacements = LinkedHashMap<Long, ByteArray>()

        val monsterEdits = LinkedHashMap<Int, Pair<Int?, Int?>>()
        monsterEdits[tPid] = rId to trId
        for (eidStr in extraMonsterIds) {
            val eid = cleanPid(eidStr).toInt()
            monsterEdits[eid] = rId to trId
        }

        val (monObj, monRaw) = UnityFsBundle.findTextAsset(cfgSf, "monsters")
            ?: throw IllegalStateException("未在 ConfigPackage 中定位到 monsters TextAsset")
        replacements[monObj.pathId] = ConfigTables.patchMonstersTextAssetRaw(monRaw, monsterEdits)
        log("[配置] monsters.bytes 已更新 ${monsterEdits.keys} -> RealId=$rId, Transform=$trId")

        var polyPatched = false
        if (polyUpdates.isNotEmpty()) {
            val polyHit = UnityFsBundle.findTextAsset(cfgSf, "pet_skin_poly")
            if (polyHit != null) {
                replacements[polyHit.first.pathId] = ConfigTables.patchPolyTextAssetRaw(polyHit.second, polyUpdates)
                polyPatched = true
                log("[配置] pet_skin_poly 已更新索引 $polyUpdates")
            }
        }

        cfgMain.data = UnityFsBundle.rebuildSerializedFile(cfgSf, replacements)
        val packedCfg = UnityFsBundle.pack(uCfg)
        val (ch, cc, csz) = writePatchedCacheBundle(CONFIG_PKG, packedCfg)
        commitManifestUpdates(cfgLm, listOf(YooManifest.PatchUpdate(cfgBundle, ch, cc, csz)))

        val records = loadActiveSwaps()
        val cfgLabel = presetLabel.ifEmpty { "改调用 #$rId" + (if (trId != null) "/#$trId" else "") }
        val cfgExtra = JSONObject().apply {
            put("realId", rId.toString())
            if (trId != null) put("transformId", trId.toString())
            put("extraMonsterIds", JSONArray(extraMonsterIds))
            put("polyUpdates", JSONObject().apply {
                polyUpdates.forEach { (k, v) -> put(k.toString(), v) }
            })
            put("headPairs", JSONArray().apply {
                headPairs.forEach { (a, b) -> put(JSONArray(listOf(a, b))) }
            })
            if (presetLabel.isNotEmpty()) put("presetLabel", presetLabel)
        }.toString()
        upsertRecord(records, CONFIG_PKG, tPid.toString(), cfgLabel, "special_call", cfgBundle, ch, origCfgBak, cfgExtra)

        // Single atomic DefaultPackage transaction: headPairs + SkillTimeline Effects routing aliases
        val headLm = loadManifest(HEAD_PKG)
        val headBundleCache = LinkedHashMap<String, Pair<YooManifest.BundleRecord, UnityFsBundle.Bundle>>()
        val headModTargets = ArrayList<Triple<String, String, YooManifest.BundleRecord>>()
        val headUpdates = LinkedHashMap<String, Triple<String, String, Long>>()
        val extraEffectAssets = ArrayList<YooManifest.AssetRecord>()
        var effectAliasCount = 0

        for ((hTargetRaw, hSrcRaw) in headPairs) {
            try {
                val ht = cleanPid(hTargetRaw)
                val hs = cleanPid(hSrcRaw)
                val thHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(ht)) ?: continue
                val shHit = headLm.parsed.findAsset(HEAD_ASSET_FMT.format(hs)) ?: continue
                val thB = thHit.second
                val shB = shHit.second
                val srcBytes = readBundleBytesOrApk(HEAD_PKG, shB.fhash) ?: continue
                val tgtBytes = if (thB.name in headBundleCache) null else readBundleBytesOrApk(HEAD_PKG, thB.fhash)
                if (thB.name !in headBundleCache && tgtBytes == null) continue
                preserveOriginalBundle(HEAD_PKG, thB.fhash, remoteBundleDataPath(HEAD_PKG, thB.fhash))

                val srcBundle = UnityFsBundle.unpack(srcBytes)
                val srcSf = UnityFsBundle.parseSerializedFile(srcBundle.mainSerializedNode().data)
                val srcTex = UnityFsBundle.listTexture2Ds(srcSf).firstOrNull { it.name == hs } ?: continue
                val srcBmp = UnityFsBundle.decodeTexture2D(srcBundle, srcTex)
                val entry = headBundleCache.getOrPut(thB.name) { thB to UnityFsBundle.unpack(tgtBytes!!) }
                UnityFsBundle.patchTexture2D(entry.second, ht, srcBmp, astcQuality = 20.0f)
                srcBmp.recycle()
                headModTargets.add(Triple(ht, getPetName(hs), thB))
                File(headCacheDir, "$ht.png").delete()
            } catch (e: Throwable) {
                log("[头像] 跳过多形态头像同步 $hTargetRaw ← $hSrcRaw：${e.message}")
            }
        }

        for ((bname, pair) in headBundleCache) {
            val (hb, uBundle) = pair
            val packed = UnityFsBundle.pack(uBundle)
            val (nh, nc, ns) = writePatchedCacheBundle(HEAD_PKG, packed)
            headUpdates[bname] = Triple(nh, nc, ns)
        }
        for ((ht, skinLbl, hb) in headModTargets) {
            val bakFile = File(backupDir, "$HEAD_PKG/${hb.fhash.take(2)}/${hb.fhash}/__data")
            val nh = headUpdates[hb.name]?.first ?: continue
            upsertRecord(records, HEAD_PKG, ht, skinLbl, "special_call", hb, nh, bakFile)
        }

        // Inject SkillTimeline Effects routing aliases when target lacks its own effects bundle
        val srcEffName = "skilltimeline_effects_$rId"
        val dstEffName = "skilltimeline_effects_$tPid"
        val srcEffB = headLm.parsed.bundleByName[srcEffName]
        if (srcEffB != null && headLm.parsed.bundleByName[dstEffName] == null) {
            val effRemote = remoteBundleDataPath(HEAD_PKG, srcEffB.fhash)
            val curEffBytes = readBundleBytesOrApk(HEAD_PKG, srcEffB.fhash)
            if (curEffBytes != null) {
                val origEffBak = preserveOriginalBundle(HEAD_PKG, srcEffB.fhash, effRemote)
                val effBundle = UnityFsBundle.unpack(curEffBytes)
                val addedCnt = UnityFsBundle.addSkillTimelineEffectAliases(effBundle, rId.toString(), tPid.toString())
                val effNewHash = if (addedCnt > 0) {
                    val packedEff = UnityFsBundle.pack(effBundle)
                    val (eh, ec, esz) = writePatchedCacheBundle(HEAD_PKG, packedEff)
                    headUpdates[srcEffB.name] = Triple(eh, ec, esz)
                    eh
                } else {
                    srcEffB.fhash
                }

                val srcPrefixLower = "assets/skilltimeline/effects/$rId/"
                val aliasPaths = ArrayList<String>()
                for (ar in headLm.parsed.assetRecords) {
                    if (ar.bundleId == srcEffB.index && ar.assetPath.lowercase().startsWith(srcPrefixLower)) {
                        val fname = ar.assetPath.substringAfterLast('/')
                        val aliasPath = "Assets/SkillTimeline/Effects/$tPid/$fname"
                        aliasPaths.add(aliasPath)
                        if (headLm.parsed.findAsset(aliasPath) == null) {
                            extraEffectAssets.add(
                                YooManifest.AssetRecord(
                                    address = "",
                                    assetPath = aliasPath,
                                    assetGuid = "",
                                    bundleId = srcEffB.index,
                                    dependIds = ar.dependIds.copyOf(),
                                )
                            )
                        }
                    }
                }
                if (aliasPaths.isNotEmpty()) {
                    val effExtra = JSONObject().apply {
                        put("aliasAssetPaths", JSONArray(aliasPaths))
                    }.toString()
                    upsertRecord(records, HEAD_PKG, tPid.toString(), cfgLabel, "special_call", srcEffB, effNewHash, origEffBak, effExtra)
                    effectAliasCount = aliasPaths.size
                    log("[时间轴路由] 已为 #$tPid 注入 ${aliasPaths.size} 条 SkillTimeline 演出入口 -> $srcEffName")
                }
            } else {
                log("[时间轴路由] 提示：本地未缓存 $srcEffName，跳过变形前演出路由注入（请先在游戏内查看一次 #$rId）")
            }
        }

        if (headUpdates.isNotEmpty() || extraEffectAssets.isNotEmpty()) {
            if (extraEffectAssets.isNotEmpty()) {
                commitManifestRebuilt(headLm, headUpdates, extraAssets = extraEffectAssets)
            } else {
                val updatesList = headUpdates.entries.mapNotNull { (bname, triple) ->
                    headLm.parsed.bundleByName[bname]?.let { YooManifest.PatchUpdate(it, triple.first, triple.second, triple.third) }
                }
                commitManifestUpdates(headLm, updatesList)
            }
            log("[清单] DefaultPackage 已原子更新（头像 ${headModTargets.size} 项，演出路由 $effectAliasCount 条）")
        }

        saveActiveSwaps(records)
        buildString {
            append("多形态改调用已生效：#$tPid → #$rId")
            if (trId != null) append("（变形 #$trId）")
            if (polyPatched) append(" · 已同步变身表")
            if (effectAliasCount > 0) append(" · 已注入 $effectAliasCount 条演出路由")
            append("，重启游戏生效！")
        }
    }

    // ------------------------------------------------------------------
    // 7. Byte-Exact Restore (Single / Video-only / All) + Live Status & Reload
    // ------------------------------------------------------------------
    fun restore(
        onlyPid: String? = null,
        onlyVideo: Boolean = false,
        log: (String) -> Unit = {},
    ): String = synchronized(lock) {
        if (bridge.isGameRunning()) {
            log("[进程] 正在安全关闭赛尔号...")
            bridge.forceStopGame()
            Thread.sleep(400)
        }
        val records = loadActiveSwaps()
        val targets = when {
            onlyPid != null && onlyVideo -> records.filter { it.targetPid == onlyPid && it.kind == "pet_video" }
            onlyPid != null -> records.filter { it.targetPid == onlyPid && it.kind != "pet_video" }
            else -> records.toList()
        }
        if (targets.isEmpty()) return "当前没有需要还原的记录。"

        val keepRecords = if (onlyPid != null) {
            records.filterNot { it in targets }
        } else {
            emptyList()
        }
        val sharedActiveBundles = keepRecords.map { it.pkg to it.bundleName }.toSet()

        val byPkg = targets.groupBy { it.pkg }
        var restoredBundles = 0

        for ((pkg, list) in byPkg) {
            val lm = loadManifest(pkg)
            val bundleUpdates = LinkedHashMap<String, Triple<String, String, Long>>()
            val rmAssetPathsLower = HashSet<String>()
            val seenBundles = HashSet<String>()

            for (rec in list) {
                val aliases = parseExtraJson(rec.extraJson).optJSONArray("aliasAssetPaths")
                if (aliases != null) {
                    for (i in 0 until aliases.length()) {
                        val ap = aliases.optString(i, "")
                        if (ap.isNotEmpty()) rmAssetPathsLower.add(ap.lowercase())
                    }
                }
                if (onlyPid != null && (pkg to rec.bundleName) in sharedActiveBundles) {
                    log("[还原] 跳过共享包 $pkg / ${rec.bundleName}（其余活跃记录仍在引用，全部还原可彻底恢复）")
                    continue
                }
                if (!seenBundles.add(rec.bundleName)) continue
                lm.parsed.bundleByName[rec.bundleName] ?: continue
                val bakFile = File(rec.backupPath)
                if (bakFile.isFile) {
                    val origBytes = bakFile.readBytes()
                    bridge.writeBytes(remoteBundleDataPath(pkg, rec.origFhash), origBytes)
                    bridge.writeBytes(
                        remoteBundleInfoPath(pkg, rec.origFhash),
                        YooManifest.buildCacheInfoBytes(rec.origFcrc, rec.origFsize),
                    )
                }
                bundleUpdates[rec.bundleName] = Triple(rec.origFhash, rec.origFcrc, rec.origFsize)
                restoredBundles++
                log("[还原] $pkg / ${rec.bundleName} -> 官方原版 (${rec.origFhash.take(10)}...)")
            }

            if (rmAssetPathsLower.isNotEmpty()) {
                commitManifestRebuilt(lm, bundleUpdates, removeAssetPathsLower = rmAssetPathsLower)
            } else if (bundleUpdates.isNotEmpty()) {
                val updatesList = bundleUpdates.entries.mapNotNull { (bn, t) ->
                    lm.parsed.bundleByName[bn]?.let { YooManifest.PatchUpdate(it, t.first, t.second, t.third) }
                }
                commitManifestUpdates(lm, updatesList)
            }
        }

        saveActiveSwaps(keepRecords)
        "已逐字节还原 $restoredBundles 个官方资源包！"
    }

    fun inspectActiveLiveStatus(): Map<String, LiveStatus> {
        val records = loadActiveSwaps()
        if (records.isEmpty()) return emptyMap()

        val pkgState = HashMap<String, Pair<LoadedManifest, Set<String>>>()
        for (pkg in listOf(PET_PKG, HEAD_PKG, CONFIG_PKG)) {
            try {
                pkgState[pkg] = loadManifest(pkg) to bridge.listCachedBundleHashes(pkg)
            } catch (_: Throwable) {
            }
        }

        val grouped = records.groupBy { statusKey(it.targetPid, it.kind == "pet_video") }
        val out = LinkedHashMap<String, LiveStatus>()
        for ((key, recs) in grouped) {
            var allLive = true
            var reason = "已生效"
            for (r in recs) {
                val st = pkgState[r.pkg]
                if (st == null) {
                    allLive = false; reason = "未找到 ${r.pkg} 清单"; break
                }
                val (lm, cachedHashes) = st
                val b = lm.parsed.bundleByName[r.bundleName]
                if (b == null) {
                    allLive = false; reason = "清单缺少资源包"; break
                }
                if (r.pkg == PET_PKG) {
                    if (b.fhash != r.newFhash) {
                        allLive = false; reason = "清单已被覆写（可能已周更）"; break
                    }
                } else {
                    if (b.fhash == r.origFhash) {
                        allLive = false; reason = "${r.pkg} 已恢复官方原包"; break
                    }
                }
                if (b.fhash !in cachedHashes && !bridge.exists(remoteBundleDataPath(r.pkg, b.fhash))) {
                    allLive = false; reason = "本地缓存缺失"; break
                }
                val aliases = parseExtraJson(r.extraJson).optJSONArray("aliasAssetPaths")
                if (aliases != null) {
                    for (i in 0 until aliases.length()) {
                        val ap = aliases.optString(i, "")
                        if (ap.isNotEmpty() && lm.parsed.findAsset(ap) == null) {
                            allLive = false; reason = "SkillTimeline 路由别名缺失"; break
                        }
                    }
                    if (!allLive) break
                }
                if (r.kind == "pet_video") {
                    val extra = parseExtraJson(r.extraJson)
                    val isVideoBundle = r.pkg == PET_PKG || extra.optString("videoKind", "") == "share_skilltimeline"
                    if (isVideoBundle &&
                        kotlin.math.abs(extra.optDouble("speed", 1.0) - 1.0) >= 1e-3 &&
                        extra.optBoolean("reencodeSmooth", true) &&
                        !extra.optBoolean("reencoded", false)
                    ) {
                        allLive = false
                        reason = "旧版无损改头（高倍速易卡顿），请点重载升级 720p·30fps 流畅重编码"
                        break
                    }
                }
            }
            out[key] = LiveStatus(allLive, reason)
        }
        return out
    }

    fun reloadActiveItem(targetPid: String, isVideo: Boolean, log: (String) -> Unit = {}): String {
        val pidS = cleanPid(targetPid)
        val records = loadActiveSwaps().filter { it.targetPid == pidS && (it.kind == "pet_video") == isVideo }
        if (records.isEmpty()) return "未找到 #$pidS 的活跃记录。"

        val primary = records.firstOrNull { it.pkg == PET_PKG || it.pkg == CONFIG_PKG } ?: records.first()
        val extra = parseExtraJson(primary.extraJson)
        return when (primary.kind) {
            "pet_video" -> {
                val spd = extra.optDouble("speed", 0.0)
                if (spd > 0.0) {
                    setPetVideoSpeed(
                        pidS,
                        spd,
                        syncTimeline = extra.optBoolean("syncTimeline", true),
                        reencodeSmooth = extra.optBoolean("reencodeSmooth", true),
                        log = log,
                    )
                } else {
                    "精灵 #$pidS 为自定义视频替换，请在「演出倍速」页重新选择视频文件。"
                }
            }
            "special_call" -> {
                val rId = extra.optString("realId", "").ifEmpty {
                    if (primary.skinLabel.contains("1400871")) "1400871" else ""
                }
                if (rId.isEmpty()) {
                    "精灵 #$pidS 缺少改调用参数，请在「多形态改调用」页重新应用。"
                } else {
                    val tfId = extra.optString("transformId", "").ifEmpty { null }
                    val extraIds = ArrayList<String>()
                    extra.optJSONArray("extraMonsterIds")?.let { arr ->
                        for (i in 0 until arr.length()) extraIds.add(arr.getString(i))
                    }
                    val poly = LinkedHashMap<Int, String>()
                    extra.optJSONObject("polyUpdates")?.let { obj ->
                        obj.keys().forEach { k -> k.toIntOrNull()?.let { poly[it] = obj.getString(k) } }
                    }
                    val hp = ArrayList<Pair<String, String>>()
                    extra.optJSONArray("headPairs")?.let { arr ->
                        for (i in 0 until arr.length()) {
                            val pair = arr.optJSONArray(i) ?: continue
                            if (pair.length() >= 2) hp.add(pair.getString(0) to pair.getString(1))
                        }
                    }
                    installSpecialCall(
                        targetPid = pidS,
                        realId = rId,
                        transformId = tfId,
                        extraMonsterIds = extraIds,
                        polyUpdates = poly,
                        headPairs = hp,
                        presetLabel = extra.optString("presetLabel", ""),
                        log = log,
                    )
                }
            }
            "builtin" -> {
                val skinObj = listBuiltinSkins().firstOrNull { it.pid == pidS }
                    ?: return "未找到 #$pidS 对应的内置作者皮肤。"
                applyBuiltinSkin(skinObj.id, syncHead = records.any { it.pkg == HEAD_PKG }, log = log)
            }
            "swap" -> {
                val skinPid = extra.optString("skinPid", "").ifEmpty {
                    cachedNameMap.entries.firstOrNull { it.value == primary.skinLabel }?.key ?: ""
                }
                if (skinPid.isEmpty()) return "请回到「自由换肤」页重新选择 #$pidS 的目标皮肤。"
                swapPets(listOf(pidS to skinPid), syncHead = records.any { it.pkg == HEAD_PKG }, log = log)
            }
            else -> "该类型记录（${primary.kind}）请在对应工坊页重新写入。"
        }
    }

    fun reloadAllInactive(log: (String) -> Unit = {}): String {
        val status = inspectActiveLiveStatus()
        val inactive = status.filterValues { !it.live }.keys.toList()
        if (inactive.isEmpty()) return "全部活跃项均已生效，无需重载！"
        var count = 0
        for (k in inactive) {
            val isVid = k.endsWith("::video")
            val pid = k.removeSuffix("::video")
            try {
                reloadActiveItem(pid, isVid, log)
                count++
            } catch (e: Throwable) {
                log("[重载失败] #$pid: ${e.message}")
            }
        }
        return "已完成重载 $count / ${inactive.size} 项失效修改！"
    }
}
